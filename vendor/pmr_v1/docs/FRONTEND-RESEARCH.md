# Live-workbench research and adopted patterns

Primary documentation inspected on 2026-10-21. These are interaction/design
references, not dependencies on the referenced services or claims that their
complete feature sets have been reproduced.

| Reference | Useful pattern | Adaptation here |
| --- | --- | --- |
| [Zotero: collections and tags](https://www.zotero.org/support/collections_and_tags) | A central item list with filtering and separately inspectable metadata | Collector's searchable problem library, literature-status filter, original source locators and scope details; no duplicated problem authority |
| [LangSmith Studio](https://docs.langchain.com/langsmith/studio) | Graph/state inspection and historical agent states | Prover's dependency graph, route board, candidate versions and explicit obligations; native Codex remains the execution environment |
| [Lean blueprint](https://github.com/PatrickMassot/leanblueprint) | A human-readable formalization blueprint linked to declarations and dependencies | Verifier's exact item/declaration reader and selectable dependency graph; source, model, written proof, Lean and human states remain distinct |
| [Overleaf history and versioning](https://docs.overleaf.com/writing-and-editing/history-and-versioning) | Version comparison and retrievable document history | Writer's delivered versus working version switch, clean/marked PDF comparison and actual diff; no browser writes into authored manuscripts |
| [Langfuse traces](https://langfuse.com/docs/observability/features/traces) | Inspectable execution observations rather than only a final answer | Common timeline, concrete command output and review/result drill-down; no inferred hidden activity |
| [KaTeX auto-render](https://katex.org/docs/autorender.html), [security](https://katex.org/docs/security.html) | Readable browser mathematics with bounded, untrusted input handling | Locally vendored renderer/fonts, disabled trust, bounded macro expansion/size and text-first rendering; license and package/file hashes retained |

The implementation is original buildless HTML/CSS/ES modules with a Python
standard-library observer. It uses no accounts, API keys, external model
adapters or remote runtime assets. Source code from the reference applications
was not copied. KaTeX is the sole vendored browser library.

## Product decisions

1. One local service, four independently addressable role pages. Each keeps its
   own mathematical workflow rather than repeating a generic log screen.
2. Read the actual native record protocol and explicit external workspace registry.
   Older mathematical acceptance and frozen evidence are preserved.
3. SSE notifications plus reconnect/polling fallback. Only actual process output
   has a process heartbeat; phase announcements and stale records have different labels.
4. Show exact mathematical content first. Hashes, file paths and execution
   details are available for drill-down rather than substituting for research.
5. Keep immutable delivery and changing working files separate. Preview and download
   original PDFs/Lean/TeX/diffs/reviews without silently editing or accepting them.

## Second interface pass: graph navigation and exact node observations

Primary references rechecked on 2026-10-21:

| Reference | Applied improvement |
| --- | --- |
| [React Flow: built-in components](https://reactflow.dev/learn/concepts/built-in-components), [viewport](https://reactflow.dev/learn/concepts/the-viewport) | Original native SVG controls for zoom/pan, minimap, fit/focus, orientation, selection and path highlighting. React Flow itself is not a dependency. |
| [Argo Workflows: DAG](https://argoproj.github.io/argo-workflows/walk-through/dag/), [enhanced dependencies](https://argoproj.github.io/argo-workflows/enhanced-depends-logic/) | Retain dependency edges, diagnose cycles/missing nodes, and distinguish runtime failure/blocking from a mathematical verdict. |
| [Prefect: states](https://docs.prefect.io/v3/concepts/states) | Node observations have explicit running/waiting/ended/failed states and expiry; step completion does not grant theorem acceptance. |
| [Langfuse: observation data model](https://langfuse.com/docs/observability/data-model) | Bind per-node activity and actual commands to the current frozen subject, with separate node history and shared build receipts. |
| [Lean blueprint](https://github.com/PatrickMassot/leanblueprint) | Put the dependency graph and selectable completion palette first. Preserve statement/model/original-proof/Lean/formal-evidence rails and human review separately. |
| [Zotero collections and tags](https://www.zotero.org/support/collections_and_tags) | Category/status/rating facets, matching counts, stable selected problem, source support and limitations beside exact locators. |
| [Overleaf version history](https://docs.overleaf.com/writing-and-editing/history-and-versioning) | Explicit frozen versus working manuscript previews, actual diff counts, PDF zoom and optional same-page-number linking. |

The graph uses deterministic layered placement with strongly connected component
detection. Unknown prerequisites remain visible instead of being silently
removed. Search/filtering preserves topology, and transport-only heartbeat
updates preserve the selected node, reading position and graph camera. No
status is inferred from the fact that a graph edge exists or a command exits 0.
