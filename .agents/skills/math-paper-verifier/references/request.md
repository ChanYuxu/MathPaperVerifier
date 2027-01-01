# Request, invocation and failure contract

Use `./mpv schema` for the exact `mpv-request/1` schema. Defaults are expanded
before freezing. Use `./mpv schema --role ROLE` for worker schemas; the engine,
not the conversational caller, prepares worker packets and session identities.
The equivalent standalone command is `python run.py start --request FILE --run
NEW_RUN --detach --port 0`; see [standalone setup](../../../../docs/STANDALONE.md).
Both launchers use the same defaults, frozen request, Codex CLI adapter and verdict.

| Parameter | Meaning |
| --- | --- |
| `title`, `source_root`, `entrypoint`, `files`, `pdf` | Exact manuscript root, TeX/PDF entrypoint, extra/computed local files and optional reading PDF. Explicitly select an edition if it is part of the verification target. |
| `execution` | `pipelined` for fresh whole papers, `sequential` for an author-first boundary, `external` for existing Lean. Compatibility mode `legacy` handles revisions and scoped work. See [phase selection](stages.md). |
| `source_mode` | `tex` by default for TeX, `edition` for a PDF entrypoint or an explicitly designated PDF. A generated reading copy does not redefine the source. |
| `trust_project_build` | Explicit authorization of the external project's executable Lake configuration. No pre-existing mathematical verdict is inherited. |
| `novelty_mode` | `research` for bounded public search and comparison, `formal` for the additional isolated comparison obligations. A claimed formal implication always needs the historical proof receipt. |
| `review_request` | Workbench-generated request for a scoped native revision, with node, exact parent binding, reader question and intent. Blind translation never receives it. |
| `scope`, `targets` | `whole-paper`, `scoped`, or `revision`; scoped tasks need target descriptions/IDs |
| `required_nodes`, `proof_route_nodes`, `proof_route` | Mandatory source IDs and original routes; route defaults to `required`; `assess` records an alternate route separately |
| `lean_project`, `packages_dir` | Existing managed Lean environment and exact shared dependency cache |
| `baseline` | Exact native run or legacy run/export: `path`, `kind`, nullable `subject` and `project`; native `subject` selects a committed attempt/job checkpoint. Optional `inventory_subject` selects a newer registry candidate from the same native run, without transferring its verdict |
| `fresh_manuscript` | Benchmark from the original manuscript. Pass the blank managed scaffold as `lean_project` and omit the previous run and handoff. The controller checks the scaffold and the workers use no earlier paper-specific Lean or review. |
| `execution_profile` | A fresh whole-paper request on a blank scaffold selects `prompt-paced` automatically with at least three worker slots and no custom draft policy. Automatic selection uses available logical CPUs bounded to 3–8 slots. Explicit `prompt-paced` or continuous mode defaults to 12. Explicit `workers` and `process_workers` apply. Advisory module review needs four slots in both pools. Use `standard` for conventional scheduling. |
| `author_mode` | [Continuous](continuous-author.md) by default for prompt-paced runs without auxiliary writers. Set `"continuous"` for a fresh untargeted whole paper with a single Lean workspace. Set `"staged"` for the old handoff, revisions, custom auxiliary writers and section/node batches. `continuous_authors` governs reuse of the same native session across turns. |
| `support_draft_seconds` | Optional wall-clock allowance for concurrent Lean support exploration in a fresh run with at least three worker slots. Use 0 to disable. A finished candidate can supply source snippets to ordinary author jobs whose intake hash matches. |
| `primary_draft_seconds` | Initial author allowance in seconds, capped by `agent_timeout_seconds`. Defaults to the agent timeout in continuous mode, 1500 for staged prompt-paced execution and 0 for standard execution. Set the profile explicitly when customizing this allowance. |
| `interface_draft_seconds` | Optional time allowance for preparing source-facing Lean declarations from the earliest committed source-first census or machine-checked provisional registry. It can fetch a same-run primary draft as soon as its source commits. The ordinary formalization still freezes and checks every declaration and local goal after graph acceptance. Defaults to 0. |
| `parallel_statement_review` | Start direct source/Lean review alongside blind Lean back-translation. A separate reviewer then checks the round trip. Requires paper/section batching and two or more workers. Both results must clear before the statement batch can merge. Defaults to false. |
| `written_proof_audit_seconds` | Optional time allowance per source-only proof review, dispatched once the source graph is approved. Later route review consumes clear source judgments with the identical edition and graph. Defaults to 1200 seconds in prompt-paced mode with at least five slots in both pools, otherwise 0. Explicit 0 moves written review into the ordinary independent proof audit. |
| `early_citation_sources` | Begin primary-source acquisition on the first machine-checked inventory. In native prompt-paced novelty work the same worker also collects search leads without deciding novelty. Verified same-graph documents can be carried into a mixed citation task. The remaining worker handles every operative use and any incomplete background use. When all uses are background, the clean archive rebuild and replay can proceed alongside documentary and proof review. All occurrences receive independent review. |
| `revision_scope` | `whole-paper` or `scoped` when reviewing a changed edition |
| `check_novelty` | Defaults on for whole-paper tasks, off for scoped tasks; out-of-scope is not a positive novelty verdict |
| `handoff` | `path`, actual manifest byte `manifest_sha256`, `source`, `return_to`; the bundle uses `mpv-handoff/1` with sender and an exact `tree_manifest` files table |
| `workers` | Ready-job concurrency, default 3 in standard mode. Branches merge serially. |
| `process_workers` | Shared limit for controller-managed subprocess launches, including nested review and Lean check pools. Defaults to `workers`. Native workers can start their own child processes. |
| `review_parallelism` | Maximum independent review scopes within a batch, default 1 and maximum 16. The program partitions each exact checklist and joins every assigned judgment. |
| `source_partition_strategy` | New prompt-paced runs default to `auto` unless the count is explicit. `fixed` honors the configured count. In auto mode the count is a ceiling. Frozen TeX, safe boundaries and the number of items determine whether to keep one author or dispatch regions. |
| `source_partition_count` | Use 0 for one author, or 2–8 within the worker-slot setting for a fresh whole paper. Adjacent theorem and proof stay together. The controller checks the whole registry, independent census and graph review under either strategy. |
| `execution_granularity`, `incremental_checks`, `continuous_authors` | Defaults `paper`, `true`, `true`; coherent author work, verified build/module reuse, and controller-assigned author continuation. `section` enables independent subsection branches; `node` is diagnostic. Reviewers always have separate fresh sessions. |
| `agent_timeout_seconds`, `command_timeout_seconds` | Per-invocation operational checkpoints; no default total token budget |
| `agent_component`, `role_bindings`, `component_bindings`, `plugins` | Trusted versioned implementation selection; mathematical roles can use different backends |
| `codex` | New tasks request `model: gpt-6.2-sol` and `reasoning_effort: high`. Explicit fields override the defaults. A named profile keeps its settings for omitted fields. Other models get no project effort override unless specified. Optional executable and `lean_lsp_mcp` commands use installed authentication. |

Set `codex.lean_lsp_mcp` to an installed `lean-lsp-mcp` binary to make Lean
diagnostics, goals and searches available inside statement and proof author turns.
The server is rooted in its private working project. On prompt-paced turns
with a prepared direct compiler, edit diagnostics use that compiler alone.
The optional editor server remains available for goal inspection and search.
Without the direct compiler, the server can also supply file diagnostics.
The adapter records the actual calls. Author feedback supports development.
Compilation, exact target checks and final isolated replay still run through
the controller. The same author can use ordinary Lean commands when the tool is
absent or an editor operation does not yield enough information.

Native author requests also expose `lean_candidate_preflight`. In paced
whole-paper statement and proof assignments this invokes the compiled
dependency check directly. A structurally valid submission can still have
an unreachable proof step, an unused witness or a forbidden proof dependency.
Use `repair_by_node` for navigation and inspect the complete errors. Any
certificate supplied at Step 3 is checked at Step 3. Explicitly open proof
obligations stay in the ledger for Step 4. Append the
relative candidate JSON path. It returns exact missing item, inference and local
certificate IDs, context mismatches, statement-file mismatches and certificates
named as unavailable conclusions. Fix the named records and retry before
submitting. The controller checks these identities before calling Lean, then
traces actual compiler-derived dependencies and reports the path for each rejected certificate in
`local-certificate-dependencies.json`. Independent reviewers still check the
original context and each relevant proof route.

A statement or proof author can omit both preliminary declaration line numbers
for a qualified Lean name with a unique declaration in the stated file. The
controller locates the declaration and records how it found the position.
The compiler supplies the final declaration locations. Authors still map
each original inference to its actual Lean source fragment.

Preflight lists local goals, certificates and other compiler bindings that
contain a proposition expression where the compiler needs a declaration name.
Give each such goal a Lean declaration and bind that declaration to its exact
source obligation. The integrated compiler still checks each actual type and proof.
Every non-definition conclusion and mandatory local goal must elaborate to a
proposition before the statement freezes. Map a specified construction to
its actual data-valued witness and a separate proposition that uses the
witness. The compiled preflight reports non-propositional goals with the
source location and actual Lean type.
For a statement project, a structurally ready submission triggers the
controller's actual compiler checks. The proof stage still has to close
every required premise. Pending optional author feedback does not postpone
the controller's checks. When a source or Lean issue calls for revision, the
same author can continue from its exact archived candidate under the same
assignment. The provisional files carry no approval.

Append `--compiled-dependencies` to the Lean candidate preflight to compile
the exact working project and trace unavailable conclusions through actual
declarations. The output gives the affected goal IDs, exact certificate type
mismatches, dependency paths, and the build and extraction receipts. Compare
the displayed existence propositions for constructions and model bridges
with the original. When the source specifies a particular object, map or
inverse, check that its defining equations are present. The advisory supports
the author's review. The controller still checks full declaration evidence at
the stage gate and obtains independent mathematical review.

At creation the controller snapshots the installed base/profile settings into
private `rules/runtime/codex/` files. Native workers use `--ignore-user-config`
plus those frozen settings, while authentication still uses the original
`CODEX_HOME`. Desktop preference edits cannot invalidate or silently alter an
active run. The CLI binary and frozen settings remain hash-checked. Runtime
settings are not part of the public reader or source ZIP.

Desktop distributions include the native command host. The controller
checks its stdio handshake during setup. If that fails, restore the full
selected CLI distribution before starting a fresh run. Background workers
use headless tools. Never use Finder or the clipboard as a fallback for a
failed command tool. If the shared intake changes, inspect the listed
paths and preserve the original failed record.

Store a run outside its manuscript root. Ordinary local TeX inputs, bibliography,
classes, styles and figures are frozen by the program. Resolve missing local
files or computed inputs explicitly; an input-freeze failure is not a mathematical
finding. For a selected PDF edition, render every page and require independent
visual and mathematical comparison. For TeX, source spans are authoritative.
An unavailable reading copy cannot grant or prevent mathematical clearance.

`start` / `resume` return structured state; input/contract failures use nonzero
exit and JSON stderr. `status RUN` is read-only. `verify RUN` checks current frozen
bindings and artifacts. `inspect-legacy PATH --subject ID` never resumes old work.
A paused/blocked/failed controller has stopped dispatching; inspect the saved
job/attempt and process receipt, fix missing environment/material, then resume.
Changed source, rules or plugin implementations require a new run. Use the exact
old checkpoint as a baseline. Code reuse never transfers a whole-paper verdict.

A handoff records where feedback belongs; the program writes a feedback file,
not an unsolicited message to another person or application.

`baseline.inventory_path` optionally supplies a separate native run for the exact
`inventory_subject`. The source edition, effective scope and frozen artifacts
must agree with the mathematical baseline. Pass a graph-review attempt to retain
its actual independent census/review evidence, subject to current revalidation.

Only the staged prompt-paced writer yields when the graph freezes. Continuous
authorship proceeds across that boundary. The program preserves exact same-run
sources and rechecks formal assignments. Local draft compilation and early
feedback remain separate from formal acceptance.
