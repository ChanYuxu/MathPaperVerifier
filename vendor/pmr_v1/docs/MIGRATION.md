# PersonalMathResearch → native Codex skills

The source is the **working tree**, including uncommitted changes, of
`Projects/PersonalMathResearch` as inspected on 2026-10-20. Source hashes and
the base commit are in `migration/source-manifest.json`. Only relevant
requirements/resources were copied; production databases, private manuscripts,
runtime sessions, credentials, caches and dependency libraries were not migrated.
The original repository is not a runtime dependency.

| Source capability | Native implementation |
| --- | --- |
| Collector baseline/update, adaptive reading and forward/backward citations | pmr-collector plus native search/file tools; compact search-record command |
| Hierarchical problems, source scope and stars | Candidate format, independent review, collector-commit, immutable revisions |
| Separate discovery and source/status review | Fresh native reviewer, actual ID, candidate/evidence hashes |
| Prover's seven research skills | Adaptive research-methods reference, native session planning/tools/subagents |
| Frozen problem, routes, failures, examples and obligations | Input/rule snapshots, immutable rounds/checkpoints and target/DAG/history checks |
| Independent challenge and complete candidate export | review and proof-candidate export gates |
| Bounded continuation and external feedback | Same-run continuation, immutable prior artifacts, exact manifest/claim feedback bindings |
| Verifier source coverage, inventory and dependency graph | Full-source native intake and independent inventory/graph review |
| Statement/model/bridge fidelity and original-proof quality | Independent node packets and distinct source/proof states |
| Lean proof, clean rebuild and axiom/trust audits | Existing shared Lean tasks, actual command receipts, independent proof review |
| Published versus assumed external premises and refutations | Explicit dependency statuses, conditional/negative report states |
| Issues-only report, complete evidence and Prover/Writer handoffs | Native report generation plus complete node table and portable evidence export |
| Writer free/polish/review/submission | Mode-specific native instructions and frozen author settings |
| Author style and W01-W40 | Adapted style reference and exact copied source requirements catalog |
| Local TeX source, protected prose, review/adjudication/edit loop | Isolated editable copy, exact-hash patches and native independent reviewers |
| clean/marked/diff/review/PDF delivery and visual review | Native filesystem/TeX/render tools, versioned delivery records |
| Final manuscript verification and author approval | Explicit fresh manuscript binding; human state remains pending |

The old execution engines, queue supervisors and selectable external model
transports are replaced by native Codex tools, context and delegation. A new
local read-only HTTP observer now supplies four live HTML workbenches for the
native record protocol; it does not wrap or start the old engines. It inherits
the user's current Codex login/model settings rather than implementing another
model client. See [live workbenches](LIVE-WORKBENCHES.md).

The record helper is a new deterministic layer. It implements snapshots,
immutability, actual process receipts, structural gates, Store writes and
portable exports. It cannot establish semantic fidelity or independence by
itself. Mathematical comparison and review remain real Codex tasks, and expert
approval remains the researcher's responsibility. The migration does not inherit
historical builds, numerical test counts, source-fidelity verdicts or publication
acceptance from the old project.

All four projects work from this complete new repository, without global skill
installation or hardcoded old-repository paths. Each root skill links to the
shared record documentation. To move them, copy the entire repository rather
than one skill folder in isolation. `.agents/skills` follows the current
[official Codex skill convention](https://developers.openai.com/codex/skills).
