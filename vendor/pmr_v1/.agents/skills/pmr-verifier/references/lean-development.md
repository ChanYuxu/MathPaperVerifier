# Source-faithful Lean development

Use this reference while translating, proving or repairing a source-bound
development. The exact-source contract in SKILL.md governs mathematical meaning;
[lean-verification.md](lean-verification.md) governs final machine evidence.
This loop improves development feedback without adding a plugin dependency or
an approval step between ordinary proof attempts.

## Step 3. Definitions and statements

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
    A("Ready node<br/>Frozen source") --> S("Library lookup<br/>Check candidate types")
    S --> B("<b>Translation Agent</b><br/>Writes Lean interface")
    B --> C("Check Lean and<br/>freeze candidate")
    C -.->|"Lean error"| B
    C -->|"Frozen interface"| D("<b>Independent Agents</b><br/>Back-translate and compare")
    D -.->|"Source mismatch"| B
    D -->|"Both checks agree"| E("Record accepted<br/>interface")
    E -->|"Proof required"| F("<b>Step 4</b><br/>Proof")
    E -->|"Definition only"| G("<b>Step 5</b><br/>Checks")

    classDef review fill:#EAF8F3,stroke:#83BCAE,color:#134638,stroke-width:1.2px;
    class D review;
    classDef milestone fill:#E7EFFD,stroke:#A3B9E1,color:#1D3763,stroke-width:1.2px;
    class F,G milestone;
    linkStyle default stroke:#416BC8,color:#2B50A2,stroke-width:1.9px;
    linkStyle 4,6 stroke:#1A856E,color:#116653,stroke-width:1.9px;
    linkStyle 5 stroke:#1A856E,color:#116653,stroke-width:1.5px,stroke-dasharray:5 4;
    linkStyle 3 stroke:#6E7C92,color:#475976,stroke-width:1.5px,stroke-dasharray:5 4;
```

Use [Lean library lookup](lean-retrieval.md) before choosing the model.
Follow the [Step 3 interface checks](interface-tools.md).

## Step 4. Proof formalization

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
    A("Frozen statement<br/>Proved premises") --> S("Library lookup<br/>Search the actual goal")
    S --> B("<b>Proof Agent</b><br/>Formalizes proof")
    B --> C("Check proof<br/>and step bindings")
    C -->|"Scoped evidence"| R("<b>Independent Agent</b><br/>Reviews original and Lean")
    R -->|"Direct proof"| G("<b>Step 5</b><br/>Checks and review")
    R -->|"Branch proof"| I("<b>Coordinator</b><br/>Checks before and after merge")
    I -->|"Checked handoff"| G
    C -.->|"Proof diagnostic"| B
    R -.->|"Review finding"| B
    B -.->|"Graph issue"| D("<b>Step 2</b><br/>Revise graph")
    B -.->|"Interface issue"| E("<b>Step 3</b><br/>Revise interface")
    B -.->|"New goal or changed imports"| S

    classDef review fill:#EAF8F3,stroke:#83BCAE,color:#134638,stroke-width:1.2px;
    class R review;
    classDef milestone fill:#E7EFFD,stroke:#A3B9E1,color:#1D3763,stroke-width:1.2px;
    class G milestone;
    linkStyle default stroke:#416BC8,color:#2B50A2,stroke-width:1.9px;
    linkStyle 3,4,5 stroke:#1A856E,color:#116653,stroke-width:1.9px;
    linkStyle 8 stroke:#1A856E,color:#116653,stroke-width:1.5px,stroke-dasharray:5 4;
    linkStyle 7,9,10,11 stroke:#6E7C92,color:#475976,stroke-width:1.5px,stroke-dasharray:5 4;
```

Use [Lean library lookup](lean-retrieval.md) for proof prerequisites and goal
search. Follow the [Step 4 proof checks and handoff](proof-tools.md).

## Inspect the actual environment and goal

Work in the owning shared task with its pinned imports and toolchain. Inspect
available tool descriptions before using an LSP or search service; names and
capabilities from another plugin are not available merely because its manual
mentions them. If available, use live-file goal, type/hover, diagnostics and
premise-search tools against the current file and position. Verify that their
workspace and file revision match the candidate.

Without those tools, search the actual project and dependency sources with
`rg`, inspect relevant declarations, and run `lake env lean <relative-file>` or
`lake build <module>` from the task root. For an unclear intermediate goal,
use an isolated scratch example with the same imports, binders, namespaces and
local instances. Lean's actual `trace_state` output or diagnostics can expose
the context; do not invent a goal state from memory. Keep failed probes outside
accepted modules, remove temporary instrumentation, and preserve useful output
as development evidence. Scratch-file checking is not a final clean build.
Unavailable optional tools do not justify installing services, changing pins
or stopping other ready work. Identify a missing required Lean environment
honestly rather than substituting an unrelated toolchain.

## Search and design before adding theory

For a target or proposed helper, state its exact type and inspect nearby APIs.
Use the [Lean lookup and verification commands](lean-retrieval.md) to find
declarations and test their use in the current project. Use the
[local research library](../../../../docs/LOCAL-RESEARCH-LIBRARY.md) for related
manuscript passages or Prover claims.

Compare carriers, universes, quantifier order, side conditions and constructions
before adopting an existing theorem. Record unsuccessful queries and the gap when
new infrastructure is needed. Search misses establish only the inspected API
gap, not mathematical novelty or absence from every library. Reopen search when
the goal's representation changes; do not turn discovery into a fixed query
quota or an endless prerequisite to proving a clear missing lemma.

Design typed interfaces top down and prove prerequisites bottom up. Prefer a
faithful library model. Check how total functions with off-domain values, bundled
structures, subtypes and coercions represent the source domain. A definition's
arbitrary parameters and a theorem's stronger hypotheses need separate checks.

Provide useful equality/extensionality, coercion and simplification lemmas near
new definitions so downstream proofs need not repeatedly unfold implementation
details. Choose a consistent internal normal form, with proved conversions where
needed. Add simplification attributes only after considering their direction
and effect on existing proofs. An unfinished interface stays an unproved spec
or work obligation; it cannot supply a proof import. Do not introduce `sorry`
or axioms to obtain a seemingly ready parallel skeleton.

## Repair from evidence and keep interfaces stable

Keep the frozen declaration header stable while solving its body. Inspect the
actual reported goal and error before changing tactics: determine whether the
cause is a missing import/API, coercion or instance, a mismatched interface, an
incorrect mathematical step, or an operational failure. Try a focused repair,
check the affected file/module, and revise the plan from the result. A source
defect requires a separately indexed correction, not a weaker replacement header.

Structure a nontrivial proof around mathematical steps using local facts,
focused case blocks or `calc` where useful. Extract a helper when its interface
captures a reusable or independently reviewable argument, or isolates a fragile
case; search for that interface first. Minimize internal helper hypotheses when
sound, without deleting hypotheses from required source wrappers. Preserve such
wrappers even when they are short applications of Mathlib. Prefer mathematical
names and the existing project's style over fixed proof-length limits or blanket
rules against single-use helpers.

After a failed approach, save the exact remaining obligation, attempted route,
actual diagnostic and next discriminating check. Reconsider the representation,
missing lemma or proof route instead of repeating unrelated tactic guesses.
Continue independent ready nodes while a dependency is unresolved. A replacement
proof route does not establish that the original prose proof was valid.

Distinguish a failed inference from a false conclusion. For a refutation, prove
the exact negation or exhibit a Lean-checked witness satisfying all printed
hypotheses and falsifying the conclusion. Obtain independent source/witness
review and current Lean and axiom evidence. Give a repaired statement its own
revision ID and review, linked to the original in the [report](report-format.md).

## Refactor only for a concrete benefit

Reuse existing APIs and extract repeated arguments when they improve clarity,
stability or genuine reuse. Measure an observed slow elaboration or build before
optimizing it; identify the actual declaration or tactic responsible. Do not
raise global resource limits or golf every proof as a default acceptance stage.
Use available, pinned-version-compatible lints that fit the downstream project;
a Mathlib contribution's full house policy is not automatically this task's policy.

Keep a refactor's source-facing types and model contracts fixed. Recheck affected
dependents, actual expanded types and axiom footprints, and renew the affected
proof/source review bindings under the shared change-impact workflow. A local
compile or prettier proof does not replace the final full-project source rebuild,
all-declaration audit, fresh kernel replay and independent acceptance review.
