# Native parallel agents and integration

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
    A("<b>Coordinator</b><br/>Reads graph") --> B(["Ready?"])
    B -.->|"Blocked"| C("Record blocker<br/>Continue other jobs")
    B -->|"Ready"| D("Assign packets<br/>and owned files")
    subgraph Workers["Parallel branches"]
        E("<b>Step 3</b><br/>Translate interface")
        F("<b>Step 4</b><br/>Prove frozen target")
    end
    D --> E
    D --> F
    E -->|"Lean interface"| G("<b>Independent Agents</b><br/>Review math and Lean/source")
    F -->|"Lean proof"| G
    G -.->|"Review finding"| A
    G -->|"Review cleared"| H("<b>Coordinator</b><br/>Integrates and checks")
    H -->|"Next ready jobs"| A

    classDef review fill:#EAF8F3,stroke:#83BCAE,color:#134638,stroke-width:1.2px;
    class G review;
    linkStyle default stroke:#416BC8,color:#2B50A2,stroke-width:1.9px;
    linkStyle 5,6,8 stroke:#1A856E,color:#116653,stroke-width:1.9px;
    linkStyle 7 stroke:#1A856E,color:#116653,stroke-width:1.5px,stroke-dasharray:5 4;
    linkStyle 1 stroke:#6E7C92,color:#475976,stroke-width:1.5px,stroke-dasharray:5 4;
```

The coordinating Codex session owns the source inventory, exact interfaces,
dependency DAG, accepted artifacts and final integration. Use native agents;
do not add another LLM service or launch nested Codex processes.

## Run citation and contribution checks in parallel

For a whole-paper run, once the mathematical dependency graph is frozen and
its independent review has passed, assign a separate Agent to check citations
at each use and assess the paper's contributions and novelty. Start that
assignment alongside Step 3 interfaces and continue it as Step 4 proofs
become ready. Supply the frozen manuscript, the reviewed graph, the main
results and the stable source and citation-use IDs.

Record exact cited versions and excerpts, and the hypotheses and conclusion
used at each operative citation. Bind each author claim to its main result
IDs, the closest prior results and the limits of the search. Use the existing
[citation and contribution records](manuscript-evidence-tools.md#steps-45-citation-and-contribution-evidence).

Send each item requiring Lean evidence to the corresponding formalization
task with its node, use and premise IDs or comparison ID, exact target and
source evidence. Use the [local checks](verification-contract-tools.md#steps-35-when-a-local-lean-check-is-required)
for required citation premises and conclusion bridges, and
[historical comparison checks](historical-comparison-tools.md#freeze-the-source-and-prove-the-comparison)
for certified reductions and extensions. Track these items until their
current Lean evidence is available. Feed any newly discovered source item or
dependency edge back to Step 2 for graph review.

At integration, include the per-use citation and contribution records and
their applicable Lean receipts in the Step 5 review packet for the same
frozen integrated project and reviewed graph. Obtain fresh independent review
of citation applicability, the exact scope supported by each contribution,
and the corresponding current evidence.

## Choose and assign ready work

Use this prompt in the coordinating session for each scheduling pass.

> Read `workflow-status RUN` and inspect the exact jobs and current prerequisite
> receipts. Use `--all` if the default list hides relevant work and the full
> queue is small enough to inspect. Trace blocked required results to the
> ready jobs that can unblock them. Give priority to foundations needed by
> several in-scope results and to the next unresolved prerequisite of a
> difficult target. Keep independent branches moving while a bottleneck waits.
>
> Choose a batch that fits the available agents and build capacity. Group
> related ready nodes and give one worker ownership of each Lean file in
> a shared worktree. Use isolated worktrees for concurrent work that touches
> the same file. When useful, split a difficult proof into typed subgoals or
> explore alternatives in isolation. Assign one owner of the job and of the
> candidate that will be integrated.
>
> For each assignment, give the worker the job IDs and versions, prerequisite
> receipts, source spans and hashes, target declarations and types, relevant
> definitions, permitted imports, owned files, focused checks and expected
> artifact. Save the assignee, boundaries and a short reason for the choice
> in the coordinator's working checkpoint. Refresh the ready list when new
> evidence or available capacity changes the plan.

Use the assigned session's current claim for each node and bind it to the
receipt with [the workflow commands](workflow-tools.md#claim-and-complete).
A batch can share a Lean snapshot and audit while retaining per-node receipts.
Work from the frozen prerequisites and keep repairs to shared definitions or
interfaces with their owner and the corresponding review. For statement
work, issue [separate back-translation and semantic review packets](interface-tools.md#back-translate-and-compare-independently).

Keep mathematical planning, foundation development, construction proofs and
source wrappers coordinated through typed interfaces. Only real proved
dependencies enter proof imports. Unfinished work stays an explicit goal/spec
and checkpoint; do not insert temporary mathematical axioms or `sorry` to make
a parallel branch appear ready. Reconcile naming, notation, universe assumptions
and bridge conventions before integrating branches.

The coordinator may have one ready branch in statement translation and
another in proof formalization. For each proof assignment, hand off the frozen
source and Lean interface, its independent fidelity review and the proved
prerequisites. Freeze proof assignments and run the merge checks with
[Step 4 proof evidence](proof-tools.md).

## Review and integration

Use two independent review perspectives:

- **Mathematics:** original proofs, counterexamples, hidden assumptions, all
  substantive claims, repaired arguments and downstream implications.
- **Formalization/source:** actual Lean types and definitions, source qualifiers,
  intended constructions, constant dependencies, axioms and interface coverage.

Reviewers get original evidence and the actual candidate, not the worker's
preferred verdict or private reasoning. Save actual fresh IDs, full returned
reviews and content hashes. Nobody approves their own work. A final fresh
reviewer examines the whole integrated tree, including review/gate failure
paths. Review changes after source/type/proof revisions and retain old findings.

Integrate ready branches continuously. Run focused checks after each change,
full rebuilds at integration milestones and complete final gates once ready.
Coordinate failures by their actual cause: missing API, wrong interface,
proof method, inaccessible source or runtime problem. Reallocate useful
independent work while a genuine dependency is blocked. Save worker progress and
the exact next action at checkpoints; worker reports do not count as acceptance.
