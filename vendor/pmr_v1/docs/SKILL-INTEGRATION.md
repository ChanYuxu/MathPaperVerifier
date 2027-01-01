# Community methods integrated into the research skills

This note records methods selected from community skill sources inspected on
2026-10-23. It supports maintenance and attribution, not required reading for
every run. The four `pmr-*` skills remain the entrypoints; their role rules,
the current task and the [pipeline contract](PIPELINE-WORKFLOW.md) govern work.

## What each stage gains

| Stage | Adopted methods | Effect on research decisions |
| --- | --- | --- |
| Collector | Reproducible queries and screening, terminology calibration, version-aware deduplication, claim-to-source evidence and later-resolution searches. | A bibliographic hit becomes a reading candidate. An exact read passage supports its actual mathematical scope; search gaps and unavailable texts stay explicit. |
| Prover | Exact problem parsing, independently generated proof mechanisms, assumption/quantifier checks, deliberate falsification and a journal of surviving routes and failed steps. | Choose obligations from mathematical evidence. Numerical patterns prompt research; exact counterexamples require admissible objects and complete arguments. |
| Verifier | Search the pinned library before reproving, inspect actual goals/types, design faithful reusable interfaces, complete lemmas incrementally and refactor against preserved contracts. | Resolve type/model mismatches before expensive final checks. Optional editor tools help development; Lean checks and independent source/proof reviews decide separate gates. |
| Writer | Semantic mathematical language, equation-aware exposition, claim/source/version support and protected local revision. | Improve readability while preserving mathematical force. A language repair cannot establish existence, equivalence, priority or proof correctness. |

The skills load detailed methods when useful, without importing entire manuals
or requiring community plugins. Additional notes are ordinary working artifacts,
not new backend status fields or acceptance APIs. Use documented record schemas.

## Sources and selected boundaries

Links identify primary source files. SHA256 prefixes identify the exact inspected
text, not Git commits or future upstream versions. Full hashes and Git blob
identities are retained in the integration evidence packet outside the checkout.

| Source | Inspected SHA256 prefix | Adopted / adapted |
| --- | --- | --- |
| [K-Dense literature-review](https://github.com/K-Dense-AI/scientific-agent-skills/blob/main/skills/literature-review/SKILL.md) | `16a9e85bcdcb` | Search design, screening reasons, known-report calibration and unavailable full texts; no clinical review machinery imposed on mathematics. |
| [K-Dense citation-management](https://github.com/K-Dense-AI/scientific-agent-skills/blob/main/skills/citation-management/SKILL.md) | `dc79fe1e8438` | Bibliographic identity, version/dedup checks and source locations; metadata alone never verifies a theorem. |
| [K-Dense research-lookup](https://github.com/K-Dense-AI/scientific-agent-skills/blob/main/skills/research-lookup/SKILL.md) | `8da1618350bf` | Traceable evidence packets; no reference quota or required paid retrieval service. |
| [K-Dense scientific-brainstorming](https://github.com/K-Dense-AI/scientific-agent-skills/blob/main/skills/scientific-brainstorming/SKILL.md) | `06f73b715563` | Independent initial routes, critique and revisiting assumptions; no score or vote establishes a theorem. |
| [Wholiver Math.Skill](https://github.com/Wholiver/Math.Skill/blob/main/SKILL.md) | `5f1aa40405a9` | Domains, quantifiers, route selection and boundary checks; a fixed number of checks or finite trials is not proof. |
| [agent-research-skills math-reasoning](https://github.com/lingzhi227/agent-research-skills/blob/main/skills/math-reasoning/SKILL.md) | `00b0d6cbb61d` | Explicit assumptions and derivation; mathematical modeling here does not introduce Lean into Prover. |
| [cameronfreer lean4](https://github.com/cameronfreer/lean4-skills/blob/main/plugins/lean4/skills/lean4/SKILL.md) | `f6a6437fa0ec` | Library-first development, goal/type inspection and evidence-driven replanning; no assumed slash commands, hooks or installed server. |
| [Trail of Bits writing-lean-proofs](https://github.com/trailofbits/skills/blob/main/plugins/writing-lean-proofs/skills/writing-lean-proofs/SKILL.md) | `fb2ad9c463ac` | Interfaces before dependent proofs, helper lemmas and incremental checks; totalization must not silently replace the source carrier. |
| [CBirkbeck mathlib-quality](https://github.com/CBirkbeck/mathlib-quality/blob/main/skills/mathlib-quality/SKILL.md) | `f30afca2b428` | Reusable APIs, maintainability and measured performance repairs; retain source-facing wrappers for printed statements. |
| [TianhuaGao math-prose](https://github.com/TianhuaGao/math-prose/blob/main/SKILL.md) | `c51614b0be22` | Mathematical contract, semantic verbs, logical force and structural revision; no phrase quota or broad rewriting of protected prose. |
| [K-Dense scientific-writing](https://github.com/K-Dense-AI/scientific-agent-skills/blob/main/skills/scientific-writing/SKILL.md) | `511a2096bebe` | Claim/source provenance, version consistency and distinct drafting/evidence/approval; empirical structures only when applicable. |

Excluded: search-miss definitions of novelty, fixed paper/database/round counts,
unrelated hardcoded paths, mandatory external accounts, artificial figures,
plugin-only commands and automatic commits, push or submission. The inspected
`monotykamary/math-skill` entrypoint describes Bend tutoring, so it is not used
as a Lean dependency. Generic empirical quality scores do not judge proofs.

These are synthesized methods rather than vendored packages. No external skill
code is executed by the integration. Future copying of assets or installation
requires checking the actual package license and runtime for that separate task.

## Preserve the user's workflow

- Collector identifies the exact public problem and source support; Prover
  develops natural-language mathematics; Verifier owns Lean and source/model/
  proof correspondence; Writer builds an article from supported results.
  Handoffs retain one identity, exact target, versions, evidence and obligations.
- Continue the complete authorized task across operational checkpoints. A local
  failure blocks affected obligations while independent work continues. A
  planning checkpoint is not a round cap, reduced theorem or completed result.
- Fresh independent native review, exact statements, honest novelty and the
  strict full-paper requirements remain. Record human approval only when
  actually supplied; do not add permission questions for authorized work.
- Show the question, result, current stage and real blockers in the linked
  workbenches. Method notes, IDs and hashes belong in details. Guidance changes
  do not fabricate live activity or upgrade historical verdicts.

## Validate at the correct scope

Run the official validator on changed skills and check local reference targets.
For substantial behavioral changes, use fresh independent forward trials with
the skill, a realistic request and minimum raw input, withholding the editor's
intended answer and prior findings. Isolate generated artifacts, save actual
reviewer identities and complete outputs, then inspect their mathematical and
editorial decisions. Repair observed defects and re-review changed subjects.

Source-only maintenance does not certify an old theorem again or require
fictitious Lean builds. Helper changes additionally require the repository's
full tests and doctor. Distinguish resource structure, software checks, scoped
proof, source fidelity and delivery acceptance; none substitutes for another.
