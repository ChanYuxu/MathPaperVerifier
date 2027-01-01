# Verification report and evidence table

Save one JSON subject with `inventory` (all stable IDs), `coverage` (including
`complete` and actual full-source reading/independent inventory evidence),
`nodes`, `findings`, `runtime`, and `delivery`.

Freeze the report JSON as a single-file subject checkpoint. Put excerpt/project
folders in separate evidence checkpoints, preserving resolvable relative paths
and their file hashes; do not use the folder containing report, manifests and
other JSON files as the preflight subject. Reviewers still receive the complete
original evidence. See [packet preparation](../../../../docs/PIPELINE-WORKFLOW.md#cheap-checks-before-expensive-review-and-kernel-replay).

New runs use `verification_policy=strict`. Include all numbered mathematical
items and operative prose claims, not only the main theorem. The public mapping
below is source-exact; stronger internal results need exact public wrappers.
Add the [program-checked source registry](source-registry.md) to the final
report. Earlier single-file and combined revision records retain their scope.
For each non-background node:

```json
{
  "id": "N001", "kind": "theorem", "is_main": true,
  "statement": "Exact original statement",
  "source_locator": "paper.tex:42 / Theorem 2.1", "source_sha256": "actual source hash",
  "source_excerpt_sha256": "actual excerpt hash",
  "lean_declarations": ["Paper.theorem_2_1"],
  "assumptions_relation": "exact", "conclusion_relation": "exact",
  "model_relation": "exact", "coverage_status": "exact_wrapper",
  "implementation_provenance": "new",
  "statement_fidelity": "passed", "model_fidelity": "passed",
  "original_proof": "faithful", "formal_status": "proved",
  "packet_id": "CHECKPOINT-of-final-source-and-proof-packet",
  "review_id": "REVIEW-bound-to-that-exact-packet",
  "proof_sha256": "actual proof file bytes hash",
  "expanded_type_fingerprint": "actual normalized type hash",
  "axioms": ["propext", "Classical.choice", "Quot.sound"],
  "external_dependencies": [],
  "commands": {
    "lean-build": "CMD-actual-build",
    "lean-type": "CMD-actual-type-check",
    "lean-axioms": "CMD-actual-axiom-output",
    "lean-clean-build": "CMD-actual-clean-rebuild",
    "lean-kernel-replay": "CMD-actual-fresh-replay"
  },
  "dependencies": [],
  "statement_dependencies": [],
  "proof_dependencies": []
}
```

The literal values above are illustrative, not evidence. Each command ID must
refer to an actual saved process receipt with successful unchanged input
bindings that include this proof hash. Each packet review must be independently
passed and bound to the exact packet. The helper checks those recorded links;
The packet contains the actual proof file and a separately saved exact source
excerpt whose bytes match `source_excerpt_sha256`. The node's `source_sha256`
must identify the frozen input file/tree or a file in an explicitly named
`source_artifact` checkpoint (for an additional external source).
The reviewer must check semantic correspondence, expanded types, output and
actual dependency/axiom lists. Register every operative external result and use
explicitly. The historical `external_dependencies` field may still be read for
older checkpoints.

Adapted/reused items additionally need `implementation_origin`. Proved encoding
equivalence needs actual reviewed bridges. Inlining is permitted only for an
unnumbered internal fact (`numbered=false`) with `owning_declaration`. A
definition may use `formal_status=defined`; its source interface, type/model,
dependencies and actual kernel checks still require evidence. Open questions
and background items remain non-proof items and cannot become proof premises;
promote any operative cited result to a fully checked mathematical node. A main
flag on a background item or open question cannot establish a main conclusion.

Treat historical `published_axiom` and `assumed_pending` as open proof
obligations. For current conditional results, put the named proposition in the
public type as an explicit premise. Strict completion requires actual proofs
of the external results used by Lean. A refuted theorem remains `refuted` even when its negation has a
complete formal proof. Record `corrects_source_id`/original ID and the changed
statement for a separate proved correction; never overwrite the original item.

Check the paired PDF and Lean display using the
[reader checks](source-archive-and-workbench.md#reader-and-export-checks).

## Whole-project evidence

For new runs, [Step 5 checks and handoff](check-tools.md) produce the Step 6
report. They derive the declaration mappings and bind `step5_checks_artifact`
and `step5_review_id`. Use the resulting report subject with its exact
evidence. Earlier runs retain their recorded individual command/packet gates.

For a run using the [Step 3 interface records](interface-tools.md), set
`source_graph_artifact` to the reviewed source graph. Keep its source IDs,
statement bindings and typed dependencies. The mapped declarations in the
final report must agree with the accepted definitions and the checked
Step 4 proofs in the current Lean environment.
Use `proof_handoff_artifacts` to bind the [checked Step 4 handoffs](proof-tools.md#recheck-and-hand-off-to-step-5).

Add `project_artifact`, the checkpoint ID of the
[complete archived Lean project](source-archive-and-workbench.md#lean-project-organization-and-storage).
All reviewed proof hashes must occur in that project.

`project_commands` maps these kinds to actual successful command receipts:
`lean-project-build`, `lean-clean-build`, `lean-dependency-audit`,
`lean-placeholder-scan`, `lean-kernel-replay`. Each receipt binds every current
project Lean/config/pin file. `declaration_catalog_artifact` references actual
public/private declarations, types, axiom/dependency output and their source.

For a separately checked proof supplement in an interim report, use
`supplemental_lean_sources` to register its evidence checkpoint, local file,
module, SHA-256, and direct `lean-build` receipt. The receipt must bind the
actual source used by `lean --trust=0 --root=… -o …`. Use
`supplemental_lean_declarations` on each corresponding paper node and put
the declaration's exact file and SHA-256 in its `lean_sources` mapping.
Both readers label this code as a compiled supplement. The project commands,
catalogue and acceptance gates above always apply to the primary project.

The `lean-placeholder-scan` receipt's stdout must be the actual JSON from the
bundled source scanner: `schema_version=pmr-lean-placeholder-scan/1`,
`complete=true`, `findings=[]`, `source_hashes` equal to all final project
Lean/config/pin hashes, and `scanned_files` mapping every such relative path to
its hash. Raw `rg` output or a success label cannot meet this gate.

The catalogue is one JSON file, identical to the actual
`lean-dependency-audit` stdout, with `schema_version=pmr-lean-declarations/1`,
`complete=true`, `includes_private=true`, `includes_unused=true`, the same
`source_hashes`, and a nonempty `declarations` list. Each entry records
`lean_name`, `kind`, exact expanded `type` text, `expanded_type_fingerprint`
(SHA-256 of that UTF-8 text), project `source_sha256`, actual transitive
`axioms` and direct `dependencies` arrays. Include every mapped declaration and
every other local public/private constant; imported library constants may be
referenced by name in dependency lists. Nonstandard axioms anywhere in the
catalogue block strict completion. An empty or unrelated checkpoint is not an
audit. Always record `expanded_type_fingerprints` as the complete exact
name-to-hash map, including singleton nodes: the live workbench uses that map.
Retain `expanded_type_fingerprint` for the primary declaration; for a singleton
it equals that declaration's catalogue fingerprint. Bind mapped declarations
in separate files through `lean_sources` and include each file in the packet
and receipts. Each mapped entry's source hash equals its reviewed file hash, and the axiom union
equals the node's actual output. Independent review checks actual environment
extraction and coverage.

Add `inventory_packet_id`/`inventory_review_id` and
`graph_packet_id`/`graph_review_id`. Each raw packet contains `input_sha256`
equal to the frozen source snapshot. The inventory packet's `inventory` exactly
matches the final ID list; the graph packet's `prerequisites` maps every node ID
to its exact `dependencies` array. Both receive fresh independent reviews of the
source, not existing pass labels. `context_dependencies` may be displayed but
are not proving prerequisites. Include definitions used in statements or proofs
as real prerequisites, even if Lean expands them without a named theorem call.
Missing/circular edges block completion. Generate `source_items`, `nodes` and
graph packets from the same current binding table; preflight agreement cannot
prove that the original source inventory or dependency list is complete.

Recheck this graph after changing a source-facing wrapper or its declaration
mapping. Read actual expanded types and proof bodies: a specialized wrapper can
introduce construction dependencies absent from its earlier generic helper.
Record independently proved shared infrastructure with its actual declaration,
proof hash and dependency ownership. Do not require an entire aggregate source
node merely because one independent helper also appears in its mapping. If an
aggregate conceals a real ordering cycle, split the facts or narrow the mapping;
never drop a necessary dependency simply to obtain a DAG.

## Revision evidence

Use the [revision review procedure](revision-review.md) to select a baseline,
calculate the impact and recheck affected evidence.

With the source registry, the JSON has schema `pmr-verifier-impact/2` and a
digest. `review_queues.statement` and `review_queues.proof` follow the old
and new source/Lean dependencies independently. The evidence includes paths,
triggering changes and relevant old/new values. A changed model definition can
affect an unchanged theorem type. A proof-only edit queues downstream proof
reviews, including changes through private helpers. Changes outside the
registered excerpts, changed pins or incomplete older evidence can expand the
scope. `review_queue` is the union of the node IDs in both lists.

For an edition with a nonempty queue, the final independent review of the exact
report includes this field:

```json
{
  "change_impact_review": {
    "impact_sha256": "<from review-packet change_impact.sha256>",
    "nodes": [
      {"id": "SOURCE-ID", "dimension": "proof", "decision": "no_change_needed", "reason": "<specific source/Lean evidence>"}
    ]
  }
}
```

Each queued ID and dimension needs exactly one decision. Legacy comparison
records with no separate dimensions continue to use one decision per ID. Use `no_change_needed` when the
node remains valid without edits, `revision_verified` when the current edited
node has been verified, `needs_revision` for an outstanding change, and
`unresolved` when evidence is insufficient. A changed dependency can be
correct without changes to its dependents. Check the actual original statement,
proof and Lean declarations. For new runs a missing, stale, incomplete or
unresolved impact review prevents a positive export verdict. The full current
build, kernel replay and independent semantic checks still apply.

## Native semantic review and live proof cards

For current report-route review, return the
[hash-bound source evidence decisions](source-registry.md#independent-review-and-deliverables).
The existing **raw returned node review** contract records source/model and
original-proof findings. On historical runs the server converts `node_verdicts` into frontend
`proof_correspondence`; a raw top-level `proof_correspondence` array alone is
ignored. A prose `per_node_findings` list alone does not fill proof cards either.
Keep those narratives if useful, but supply the actual structured judgments:

```json
{
  "node_verdicts": [
    {
      "id": "SOURCE-ID",
      "source_sha256": "<current source file hash>",
      "source_excerpt_sha256": "<exact excerpt hash>",
      "statement_fidelity": "unresolved",
      "model_fidelity": "unresolved",
      "assumptions_relation": "unresolved",
      "conclusion_relation": "unresolved",
      "original_proof": "unresolved",
      "lean_proof_correspondence": "unresolved",
      "lean_proof_correspondence_reason": "<actual source/proof comparison>",
      "mapped_declarations": [
        {
          "lean_name": "Project.source_item",
          "source_file": "Project/Result.lean",
          "source_sha256": "<actual Lean file hash>",
          "expanded_type_fingerprint": "<actual catalogue type fingerprint>"
        }
      ]
    }
  ]
}
```

This is a shape example, not an accepted review. The reviewer supplies actual
current hashes, all mapped declarations and genuine judgments. Every displayed
proof node needs exactly one matching row. The declarations must equal the
node's full `lean_declarations` set and its plural fingerprint map; use safe
project-relative file paths. Proof-route states are `faithful`,
`different_valid_route`, `failed` or `unresolved`, with a specific reason.
Record routine completions and finite-case departures candidly. Definition
meaning, original written-proof correctness and Lean proof-route correspondence
remain separate judgments. A different valid route does not become faithful
merely because compilation or the source proof passed.

Preserve the complete original returned review and its actual reviewer ID;
never rewrite a saved narrative into a purported native judgment. If a review
omitted this contract, request an independently returned current structured
review. After registration, inspect the actual new run's named node, code and
proof card through the real server/frontend. A green strict-report gate alone
does not establish that the live proof-card handoff worked.

Each finding records its current `status` and `scope`. Unresolved high-severity
findings block formal completion unless specifically classified
`scope=original_proof`, which instead blocks the separate paper-proof judgment.
Only evidence-backed repaired findings may have `status=resolved`.

Original proof states: `faithful`, `minor_completion`, `major_gap`, `invalid`,
`unavailable`, `unresolved`. Formal states also include `conditional`,
`unprocessed`, `blocked` and `refuted`. None is silently upgraded by export.

## Step 6. Acceptance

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
    A("Exact report<br/>and evidence") --> B("Final preflight<br/>and review-packet")
    B -->|"Report packet"| C("<b>Independent Agent</b><br/>Reviews whole report")
    C -->|"Review record"| D("<b>acceptance-check</b><br/>Freeze decision")
    D -.->|"Fixable finding"| E("<b>Steps 2–5</b><br/>Repair and recheck")
    E -.->|"Updated evidence"| A
    D -->|"Closed scope"| F("<b>Step 7</b><br/>Pass or confirmed findings")
    D -->|"Interim report"| G("<b>Step 7</b><br/>Report blockers")

    classDef review fill:#EAF8F3,stroke:#83BCAE,color:#134638,stroke-width:1.2px;
    class C review;
    classDef milestone fill:#E7EFFD,stroke:#A3B9E1,color:#1D3763,stroke-width:1.2px;
    class F milestone;
    linkStyle default stroke:#416BC8,color:#2B50A2,stroke-width:1.9px;
    linkStyle 1,2 stroke:#1A856E,color:#116653,stroke-width:1.9px;
    linkStyle 3,4 stroke:#6E7C92,color:#475976,stroke-width:1.5px,stroke-dasharray:5 4;
```

[Acceptance tools](acceptance-tools.md) · [Revision review](revision-review.md)

## Step 7. Delivery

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
    A("Frozen Step 6<br/>acceptance receipt") --> B("<b>deliver</b><br/>Package and verify")
    B --> C("Open delivered reader<br/>Check links and reproduction")
    C -.->|"Delivery issue"| D("Correct evidence<br/>or rendering")
    D -.->|"Current receipt"| A
    C -->|"Ready"| E("Deliver package<br/>with recorded status")

    classDef milestone fill:#E7EFFD,stroke:#A3B9E1,color:#1D3763,stroke-width:1.2px;
    class E milestone;
    linkStyle default stroke:#416BC8,color:#2B50A2,stroke-width:1.9px;
    linkStyle 2,3 stroke:#6E7C92,color:#475976,stroke-width:1.5px,stroke-dasharray:5 4;
```

[Delivery tools](delivery-tools.md) · [Offline reader checks](source-archive-and-workbench.md#reader-and-export-checks) · [Portable delivery](portable-delivery.md)
