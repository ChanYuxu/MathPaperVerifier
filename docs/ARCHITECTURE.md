# Execution ownership and trust boundaries

## Runtime and storage from 0.13

See [the workspace](WORKSPACE.md), [the current contract](VERIFIER-SPEC.md#current-contract-for-013)
and [coverage matrix](BUILD-CHECKLIST.md). The controller composes a versioned
plan once. All launch paths use the same task and component bindings.

```mermaid
flowchart TB
  In([Web · Python · Codex]) --> Freeze[Freeze source and prepare the initial graph]
  Freeze --> Lead[Continuous Lean author]
  Freeze --> Src[Independent source reading]
  Ext([External Lean and source]) --> Cat[Build and catalogue]
  Lead --> Cat
  Src --> Checks[Bound verification obligations]
  Cat --> Checks
  Checks --> Review[Independent semantic and route review]
  Review --> Gate{Fixed acceptance}
  Gate -->|source issue| Src
  Gate -->|named repair| Lead
  Gate -->|bound decision| Out[Browser and archive checks]
  Out --> Files([Release files])
  Freeze -.-> Ledger[(Evidence and progress)]
  Lead -.-> Ledger
  Review -.-> Ledger
  Out -.-> Ledger
  Ledger -.-> Live([Live reader])
  classDef source fill:#e6f2ff,stroke:#6b93c0,color:#133f62
  classDef check fill:#dff6ec,stroke:#4a9f85,color:#184a41
  classDef product fill:#f6edff,stroke:#ad88d2,color:#472664
  class Freeze,Lead,Cat,Ext source
  class Src,Checks,Review,Gate check
  class Ledger,Files,Live,Out product
```

A scheduler transition and a model call are distinct. The shared ledger and
immutable artifact manifests bind the three execution boundaries to the same
seven-step evidence. The independent reviewer never learns a new mathematical
claim from a UI badge. Formal rechecks create a new revision. The current
assignment may invalidate a local obligation without restarting its siblings.

## Four layers

`core/` defines contracts, source bindings, immutable evidence, state transitions
and acceptance rules. It does not import a CLI or an agent implementation.
`runtime/` executes ready tasks, dispatches components and owns interruption,
recovery and publication. `components/` supplies versioned implementations.
The CLI and reader are interfaces over the same state, not alternative sources
of mathematical verdicts.

```mermaid
flowchart LR
  U[Codex prepares request] --> E[Python executor]
  P[User prepares JSON request] --> E
  E -->|Deterministic task| T[Tool component]
  E -->|Mathematical task| A[Agent runtime]
  T --> C[Bound candidate and checks]
  A --> C
  C --> V[Fixed policy and independent review]
  V -->|Revision or next ready task| E
  V -->|Delivery conditions met| R[Interactive evidence report]
```

Seven stage numbers classify work. They do not impose a whole-project barrier
between every stage: independent census, literature and proof review branches
can progress when their own inputs are available. The engine serializes
integration and invalidation. A stale attempt cannot commit after invalidation.

## Manuscript and Lean dependencies

```mermaid
%%{init: {"theme":"base","themeVariables":{"fontFamily":"Inter, system-ui, sans-serif","fontSize":"13px","lineColor":"#587a96","edgeLabelBackground":"#f7fafc"},"flowchart":{"curve":"basis","nodeSpacing":16,"rankSpacing":32}}}%%
flowchart TB
  S(["1 · Frozen paper"])
  A("Continuous author<br/>Write and compile Lean")
  I("2 · Manuscript registry")
  C("Independent census<br/>Source only")
  G("Review source roles<br/>and proof obligations")
  D("3 · Types and definitions<br/>4 · Proof terms and steps")
  B("Blind translation<br/>Lean only")
  J("Compare by item and role<br/>Keep every original claim")
  R{"Independent review<br/>of meaning and route"}
  F("5 · Integrated project<br/>Checks and whole-report review")
  Z(["6–7 · Decision and reader"])
  S --> A & I
  S -.-> C
  I --> G
  C -.-> G
  A --> D
  G -->|Cleared prerequisites| D
  D -.->|Interfaces| B
  D --> J
  G --> J
  B -.-> R
  J -.-> R
  R -->|Lean mismatch| A
  R -->|Source objection| I
  R -->|Resolved| F
  F -->|Full graph and receipts| Z
  classDef base fill:#eff6ff,stroke:#90b5e5,color:#153565
  classDef independent fill:#e9faf5,stroke:#57baa5,color:#104d49
  classDef boundary fill:#213a56,stroke:#213a56,color:#fff
  class A,I,D,J,F base
  class C,G,B,R independent
  class S,Z boundary
  linkStyle 2,4,7,10,11 stroke:#0b947c,stroke-width:1.6px
```

The author starts from intake. Dashed links carry evidence to independent
readers. A verified local prerequisite set can enter formal checks while the
remaining inventory is open. The complete paper still needs the full graph.
Draft observations and final acceptance are separate records.

| Boundary | Implementation | What can cross |
| --- | --- | --- |
| Draft to inventory | [Source markers](../src/mathpaperverifier/components/author_capture.py) | A unique label, exact span or ID can propose an association. No source edge or approval crosses. |
| Author preflight | [Consumer questions](../src/mathpaperverifier/components/source_questions.py) | Compare the actual consuming step to its goal, earlier construction and source positions. The author selects any missing support. The independent source census stays isolated. |
| Assigned reading | [Reversible evidence tables](../src/mathpaperverifier/components/reading_tables.py) | Group identical wording for this reader. Round-trip every row and route each line to its first use. Preserve independently bound judgments at every site. |
| Mathematical answer | [Question membership and expansion](../src/mathpaperverifier/components/argument_review.py) | Require one authorized owner, the full ordered list and local evidence for each ID. Recover the individual answers before the usual validation gates. |
| Census evidence | [Question and selection](../src/mathpaperverifier/components/graph_witness.py) | Compare only local ID sets within an authenticated question. Record exact orders and reasons. When two readers select different support, require an independent choice or a full assessment. |
| Disputed graph review | [Scoped adjudication](../src/mathpaperverifier/components/graph_adjudication.py) | One independent judge resolves every dispute. Original readers remain bound to reused judgments. [Impact scopes](../src/mathpaperverifier/components/graph_impact.py) bind each eligible occurrence to both signed parent judgments and require explicit independent decisions for affected premises. The controller checks all correspondences and forwards outstanding section comparisons into repairs. |
| Within a disputed theorem | [Local impact](../src/mathpaperverifier/components/graph_local.py) | A secondary judgment can be considered for reuse only when its signed evidence, exact occurrence, steps and premise origins agree. The judge checks for unrecorded links and confirms a precise scope. The controller recomputes conflicts after new findings and changed allocations. |
| Source to graph | [Independent review](../src/mathpaperverifier/components/graph_review.py) | Each original item retains its statement, proof and contextual dependencies, including any concurrent roles. |
| Compiler to comparison | [Path extraction](../src/mathpaperverifier/components/dependency_alignment.py) | A transitive path and the shortest role-specific paths, stopping at intervening paper declarations. |
| Comparison to review | [Reading packets](../src/mathpaperverifier/components/review_packets.py) | Source spans and paths are indexed once within the assignment. Check IDs and decisions remain separate. |
| Review to publication | [Evidence policy](../src/mathpaperverifier/core/fidelity.py) and [delivery checks](../src/mathpaperverifier/core/bindings.py) | An integrated receipt covers the original nodes, steps, required uses and observed differences. The viewer and index must agree. |

For example, suppose a statement uses definition D and its proof uses lemma L.
If a proof term mentions D but the translated proposition omits it, D appears in
the proof column and the missing statement dependency requires direct review.
If L occurs only in a type annotation, the proof-use requirement stays open.
An independent reviewer can explain an equivalent formulation by inspecting
the manuscripts and Lean terms. A different mathematical route requires its own
disposition. The compiler comparison never rewrites the original graph.

## Agent freedom

The default execution unit is a coherent paper batch. A controller-assigned
author continues its actual CLI session across statement/proof work and repairs;
independent translators/reviewers use separate sessions. Source files still follow
paper subsections. `execution_granularity: "section"` enables parallel subsection
branches; `core/batches.py` joins cyclic subsection groups. Workers return the
existing per-item schema; every local
goal, source step and independent checklist item remains separately validated.
`execution_granularity: "node"` is retained as a diagnostic comparison mode.
The ordinary integrated proof phase requires the complete interfaces.
Early proof review can run on cleared subsets with matching local receipts.
Individual unchanged judgments can cross batch boundaries only after exact
source/type/body/goal/environment and inference-fragment checks. Old identities
and artifact bindings remain attached; fresh workers handle changed items.
See [execution and measurement](STANDALONE.md) for scheduling and usage accounting.

A fresh paper's first Lean worker can draft in a layout derived from the frozen
TeX headings while source registration proceeds. After graph approval, the
controller can stage this same run's draft by exact heading location. When a
section number changes, the controller moves its module and updates the matching
local import tokens. The receipt records original and staged paths and hashes.
The mathematical author reconciles the draft with the approved graph, and the
usual compilation and independent review establish its status.

`components/incremental.py` maintains controller-owned build workspaces and
per-module declaration evidence. Source/import closures, configuration, tools,
actual compiled parts and external imports govern reuse. The ordinary whole
project build can use verified compilation products from the same guarded
workspace. The isolated rebuild and kernel replay start from the frozen source
archive and execute again in a clean local build directory. The skill reference
documents continuation and performance comparisons.

The fixed graph defines required kinds of work and evidence handoffs. A
mathematical component chooses its proof representation, search/reuse strategy,
helper lemmas, research tools and available native collaboration. Its submitted
inventory determines the mathematical items, inferred concepts, dependencies,
local checks and contribution claims. Independent review examines those choices.

The outer Codex session does not repeatedly select commands, copy receipt IDs,
renew leases or update timers. It supplies a request and can later ask for
status, pause or resume. Workers cannot lower acceptance criteria, manufacture
other workers' session identities or mark themselves accepted.

The same request may be supplied directly to `python run.py`; no outer Codex
session is required. `run.py`, the convenience wrapper and the installed module
entrypoint share `cli.main`. Detached children preserve the selected interpreter.
Each worker is invoked through the configured CLI with its own complete packet;
caller thread/turn IDs are removed from worker environments. Foreground observers
start before execution and expose their URL without changing final stdout JSON.

## Runtime adapter

`codex.exec` invokes the installed CLI with structured output and a new actual
session per job. A successful process exit is insufficient: the adapter also
requires observed `thread.started` and `turn.completed` events, a schema-valid
response and a valid local payload. It records actual logs, session identity,
input/cache/output counters and all supplied candidate bytes.

Requests contain evidence **references**, not repeated embedded full compiler
catalogues. The source-first census has source-only inputs. Back-translation
receives a compiler-derived Lean-only packet. Review requires a separate actual
session from candidate authors and translators. This enforces protocol and
identity separation; it is not a proof of cognitive independence or natural
language equivalence.

The adapter uses the locally verified `codex exec --json --output-schema` surface.
Reference: [OpenAI non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode).
Other runtimes implement the same public component contract; the engine and
acceptance rules do not need to know their APIs.

## Trusted and untrusted code

Core policy, configured local plugin code, the configured CLI binary, installed
Lean toolchain and operating system are trusted execution components. Their
versions and relevant source hashes are frozen. Manuscripts, retrieved files,
worker payloads and candidate success claims are evidence to validate.

Loading a new plugin is explicit local configuration, never an action requested
by worker output. A plugin is executable code, not a sandboxed data format.
Contract compatibility is necessary for replacement; tests and review of the
implementation are also required. An arbitrary malicious checker cannot be made
trustworthy merely by giving it the right function signature.

## Verdicts

Execution state (`running`, `paused`, `blocked`, `failed`, `complete`) is separate
from `accepted`, `completed_with_findings`, `interim` and human review. A process
or workflow can complete while the paper remains unaccepted. Synthetic tests
cannot establish mathematical acceptance. Token counters are observations;
missing observations remain unavailable rather than estimates.
