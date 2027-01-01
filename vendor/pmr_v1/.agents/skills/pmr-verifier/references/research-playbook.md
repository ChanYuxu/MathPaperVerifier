# Primary-source comparisons for Verifier

Inspected 2026-10-20. These are implementation ideas, not evidence that a tool
is installed here, that its benchmarks transfer, or that our paper is proved.
No third-party engine/code was copied. Choose actual installed capabilities
under the task's pinned Lean version.

The Lean skill sources below were additionally inspected from frozen public
source snapshots on 2026-10-23. Their selected methods are synthesized in
[lean-development.md](lean-development.md); their installation, command and
local approval conventions are not imported.

| Primary project/source and inspected material | Adopted practice | Important boundary |
| --- | --- | --- |
| [LeanBlueprint README](https://github.com/PatrickMassot/leanblueprint), macros and dependency graph; [PFR project](https://github.com/teorth/pfr), blueprint/code organization | Item/declaration mapping, typed dependencies, readable proof plans and collaborative module boundaries | `leanok` is an author's claim; generate our acceptance colors from current evidence, never that marker alone. A mathematical blueprint is not a kernel audit. |
| [LeanFlow formalize specification](https://github.com/epfl-lara/LeanFlow/blob/main/leanflow_specs/workflows/formalize.md), source qualifiers and review handoff | Stable exact statement contracts, source-aware proof notes, fresh statement review and focused compiler-feedback loops | Its planning/proving split leaves proof placeholders during planning. Our whole-paper task continues through proving and accepts no such placeholders; stopping the planner is not completion. |
| [Lean official proof validation](https://lean-lang.org/doc/reference/latest/ValidatingProofs/), validation layers; [lean4checker README](https://github.com/leanprover/lean4checker), deprecation/runtime command | Distinguish build, transitive axioms and fresh environment replay; record actual checker commands | The standalone checker merged into Lean as `leanchecker` from 4.28. Detect local support. Neither replay nor standard axiom checks establish the intended mathematical meaning. |
| [Comparator README](https://github.com/leanprover/comparator), statement graph and permitted-axiom comparison | Bind frozen statement definitions as well as target names/types; compare actual constant graphs where supported | The current standalone README points to integrated `lake comparator`/`lake check` from 4.35; do not upgrade pinned 4.30 tasks to use it. Definition-hole semantics still require review. |
| [Lean4Lean README](https://github.com/digama0/lean4lean), checker purpose and lineage | Consider an additional compatible checker for high-risk acceptance and disclose trust boundaries | It derives from Lean's kernel implementation and documents shared-bug risks. Do not call it wholly independent or pretend it ran. |
| [lean-lsp-mcp README](https://github.com/oOo0oOo/lean-lsp-mcp), goals/diagnostics/search/build surfaces | Use actual installed Lean diagnostics and local premise search during small proof iterations | Optional capability only; do not require a new connector, external service or installation. Tool success still needs current exact-source gates. |
| [lean4-skills entrypoint](https://github.com/cameronfreer/lean4-skills/blob/main/plugins/lean4/skills/lean4/SKILL.md), environment profiles, goal search and proof-loop methods | Search pinned libraries before building missing theory; inspect actual goals/types, keep target headers stable, and replan from focused compilation feedback | Detect tools actually available here. Do not assume its slash commands, helper runtime, plugins, fixed budgets or per-cycle user confirmations. |
| [writing-lean-proofs](https://github.com/trailofbits/skills/blob/main/plugins/writing-lean-proofs/skills/writing-lean-proofs/SKILL.md), definition/API design and helper extraction | Design faithful interfaces before dependent proofs, give new definitions a usable API, extract mathematically coherent proof steps and check actual axiom footprints | Its junk-value modeling and `sorry` skeleton patterns do not override source carriers or our explicit unproved specs. Project-appropriate lints complement strict final audits. |
| [mathlib-quality](https://github.com/CBirkbeck/mathlib-quality/blob/main/skills/mathlib-quality/SKILL.md), library discovery, decomposition and reuse | Search for a helper's actual statement before extraction; favor reusable mathematical APIs and measure observed performance problems | Retain exact source wrappers even when short. Do not adopt wrapper bans, arbitrary proof-length limits, mandatory golf/cleanup stages, implicit generalization of source targets or extra service/PR workflows. |

Our synthesis keeps five activities distinct: source mathematics, blueprint and
interfaces, implementation/reuse, independent review, and actual final machine
evidence. The fixed whole-paper contract and the author's prompt take precedence
over another project's local stop conditions or benchmark conventions.
