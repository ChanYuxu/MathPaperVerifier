# Local live workbenches

Start all four HTML frontends from the repository root:

    ./dashboard
    # http://127.0.0.1:8790/

The four pages are /collector/, /prover/, /verifier/ and /writer/.
Each projects/<role>/dashboard launcher starts the same server with that role's
URL printed first. The service uses Python 3.11+ and the standard library.
Opening or refreshing the workbench reads the saved research records.
Stop it with Ctrl-C.

Default workspaces are projects/<role>/workspace. Attach external workspaces
without copying or editing their research records:

    ./dashboard --workspace collector=/absolute/collector-workspace
    ./dashboard --case /absolute/path/stage-record.json --save-config

The --case option reads the exact four run paths from an existing case record
and attaches their containing workspaces. The --save-config option remembers
paths in ignored .runtime/dashboard.json. Future launches reuse them.
Use --config /path/to/config.json for a different registry or --port 8791 for
a different port. The server binds only to loopback.

The Verifier header and runtime monitor show a task status dot. Green follows
an observed command heartbeat. Blue marks a recent Agent progress report.
Amber shows a reported wait, and red shows a recorded execution failure.
Gray indicates no current signal or a paused or unavailable connection, with
an adjacent label explaining the case. These signals describe execution.
Formalization and review decisions have their own evidence.

## Verifier reader questions and edits

Open **问 AI** on a Verifier report to ask about the selected paper item or its
whole-report overview. Sending a question uses the locally authenticated Codex
CLI from the dashboard process in an ephemeral, read-only session. The request
includes the question, recent dialogue and bounded excerpts from the exact
open report. The send action triggers the request. Evidence links in the answer
lead back to the reader or open the archived excerpt.

To edit, select **编辑报告** in the same panel, choose the current item or
the whole-report overview, and describe the change. The model proposes the
review summary or item note and follow-up state. Review the before-and-after
preview and select **应用修改**. The browser applies it to the review area for
the exact report and item. A changed note requires a new proposal. Export the
notes as JSON to transfer them to a standalone copy of that report version.

Chat stays in the current browser page and is scoped to the report version and
item. Acceptance continues to rely on saved verification records. Use
`./dashboard --no-verifier-ai` to disable connected reader chat. A standalone
report can copy a question or an edit request with embedded excerpts and
preview and apply a matching pasted edit in the same panel.

Use **审查编辑** in the paper comparison or **审查此步** at a registered proof step
to submit a version-bound annotation, locator correction, dependency or
revision proposal. The same panel lists the resulting checks and affected
items and can download a candidate report. The offline reader downloads
proposals for import into the workbench at that exact version. Apply the
[source edit review procedure](../.agents/skills/pmr-verifier/references/revision-review.md#apply-source-anchored-researcher-edits).

Reader questions use the Codex environment of the dashboard launcher, including
its `CODEX_HOME` when set. For a separate local login, start another dashboard
with `./dashboard --codex-home /absolute/codex-profile --port 8791`. This explicit
mode uses the profile's saved login. The runtime view shows the observed login
mode and a masked email after querying that same Codex environment.

## Verifier runtime monitor

Open **运行监控** or **运行详情** for a Verifier task. The overview displays the
fixed project module count from the frozen Lean snapshot, Lake's dynamic job
count, recent milestones, and the independent formalization acceptance count.
Module progress comes from matching build output or Step 5 coverage. The ETA
uses recent Lake progress against the same total and applies to the active build.

Run Lean or Lake through `research.py command` to stream real output and attach
the command's process group. Process CPU at 100% represents one logical core.
The wrapper samples host CPU, logical cores, memory, disk space, load, uptime
and I/O when available, then saves its final sample and sampled process RSS
peak in the receipt. The wrapper collects samples even with the page closed.
For archives without a resource sample the page labels the displayed host
reading as current. The macOS memory reading estimates available bytes and
platform-dependent I/O counters are displayed only when available. If macOS
provides only process disk counters, the display names the command as the scope.
The CPU and memory bars use yellow for the selected run's monitored command
groups and green for the remainder of recorded usage. The CPU share is relative
to all logical cores. The memory split is an RSS-based estimate. An archived
split uses the process sample saved with that build.
The workspace storage bar uses the current volume and the selected run
directory's allocated size. It updates on a ten-second sampling interval
and stays available after the run ends. Linked dependency trees and other
mounted volumes lie outside the directory measurement.

The monitor shows the latest log directly, with a command selector and full
downloads. Results link to the currently bound report's raw build, declaration,
placeholder and replay evidence. Original input hashes, frozen toolchain and
dependency revisions, source downloads and the event timeline support
reproduction. Formalization acceptance retains its separate source and review
requirements.

## Shared problem library and stage navigation

Each role's default URL opens the same searchable problem library. Collector
adds a compact summary of stage coverage, literature status and categories.
Cards show the saved question and links to all four stages. Entering a question
keeps its identity in the header and top navigation while the original stage
reader displays its own actual records. Missing stages stay searchable and show
that they have not started, with an exact-target instruction to copy into Codex.

The read-only `/api/problems` view combines every attached Collector catalogue,
including catalogues without runs. It derives stage links from canonical problem
keys, exact target statements, explicit run references and hash-checked task or
manuscript handoffs. It does not use shared titles, folder proximity or citations
to identify problems. Conflicting targets remain separate; an ambiguous run stays
an independent research card. No problem store, proof verdict, review or input is
rewritten by this index. Literature status remains the Collector's saved status;
a later local proof or manuscript does not become a claim of public resolution.

Live problems appear first. Only a fresh observed process is called executing;
fresh agent reports are labelled recent progress, and stale observations do not
pin a card. A URL with `?run=<exact-run-key>` goes straight to that run's problem
and stage, without choosing an unrelated latest task. A stable `topic` parameter
preserves the problem across roles; incorrect or missing explicit targets show
an error instead of switching research subjects. The old per-run URLs still work.

When starting the preview for a particular active run, use:

    ./dashboard --run /absolute/workspace/runs/ACTUAL-RUN-ID

This attaches that exact workspace and prints its role URL with `?run=...` first.
If the preview is already running, open its corresponding run URL directly.
Use “All problems” in the problem header to return to that role's library.

## What each page shows

- Collector: independently accepted problem library, exact target and origin,
  source/theorem/page locators, bounded literature status, ratings, search coverage.
- Prover: exact target, route board, branches, obligations, claim/proof reader,
  interactive dependency graph and historical candidate versions.
- Verifier: separate source/model/original-proof/formal states, operative versus
  background items, exact declaration/source mappings, dependency graph, real
  command receipts and the original exported HTML/index. The check records
  offer a standalone `report.html` download for the selected version's export.
  Current deliveries also expose the acceptance receipt, reproduction entry and
  the Lean source ZIP when included.
  Older exports use their recorded evidence and assessment to render the offline
  reader. A checkpoint awaiting export has a disabled download.
- Writer: delivered versus unreviewed working PDFs, clean/marked side-by-side
  reader, actual diff, editable files and the run's acceptance evidence matrix.

All four also show saved progress, actual process output, independent review
history, filtered file previews/downloads and a copyable same-run continuation
prompt. The prompt is pasted into Codex by the user; the observer does not execute it.

## Reading view and technical details

The first screen shows the actual research title, current result and remaining
mathematical/source/editorial issues. Saved record IDs, hashes, raw query logs,
complete requirement matrices and historical compiler receipts remain available
in collapsed details or the run-details tab. This changes presentation only; no
old run, source hash, review, mathematical acceptance or human decision is rewritten.
Verifier suggests work from unresolved prerequisites and source/proof issues;
those suggestions neither start agents nor grant acceptance. Writer reads its
explicitly bound claim map and Verifier index only when the clean manuscript
hashes agree. Source-derived TeX macros are display-only and remain under KaTeX
trust/expansion bounds.

## Live progress from a native skill

Use the active session's real ID. Publish concise observable phase updates:

    python3 scripts/research.py progress /absolute/run \
      --phase source-reading --message 'Reading exact source statements.' \
      --session ACTUAL-SESSION-ID

    python3 scripts/research.py progress /absolute/run \
      --phase source-reading --message 'Inventoried 12 of 20 source items.' \
      --completed 12 --total 20 --session ACTUAL-SESSION-ID

    python3 scripts/research.py progress /absolute/run \
      --phase independent-review --state waiting \
      --message 'Frozen packet sent to the independent reviewer.' \
      --session ACTUAL-SESSION-ID

Report meaningful phase changes and long-operation checkpoints. Do not invent
percentages, reviewer activity, hidden reasoning traces or a process heartbeat.
The counts describe an explicitly counted local step, not mathematical acceptance.
Mark the announced step completed or failed when it ends. Old frozen runs keep
their original rules; the dashboard never retroactively fabricates progress.

The live/status.json and live/events.jsonl files are informational observations
outside the immutable proof/review/export record. A phase announcement is shown
as "最近报告"; after 120 seconds it is visibly stale. It does not establish an
active model process. Unsaved dialogue and private reasoning are not observed.

The existing command wrapper writes actual stdout/stderr as they arrive and
updates a process heartbeat. "正在执行" requires a process observation under five
seconds old. A disappeared heartbeat becomes stale. Final receipts pass through
the existing evidence gate after exit. Timeout kills the wrapper-owned process
group; actual nonzero exit codes remain failures. Live output is not accepted
proof evidence before that commit.

## Verifier phase time and observed token counts

The Verifier reader header shows “阶段用时与 token” in every view. Its summary shows
the open step's accumulated time and observed tokens, or the recorded totals
when all intervals are closed. Expand it for the Steps 1–7 breakdown. Offline
reports show the values saved at export. The coordinating session records a
start at the actual beginning of a step and an end when the
interval finishes. Close an interval before switching steps or suspending work.
Start a new interval when returning to a step. Workers continue using the
per-node progress commands for their own concurrent activity.

    python3 scripts/research.py verifier-phase /absolute/run start 1
    python3 scripts/research.py verifier-phase /absolute/run end 1
    python3 scripts/research.py verifier-phase /absolute/run start 2
    python3 scripts/research.py verifier-phase /absolute/run status

For a closed step, `breakdown STEP` reads the saved observations by session.
Use repeated `--cut` options with timezone-aware timestamps anchored to
actual checkpoints or native task events to get subinterval subtotals.

    python3 scripts/research.py verifier-phase /absolute/run breakdown 2 --cut "$REVIEW_STARTED_AT"

Each publication belongs to exactly one interval `(start, end]`. The
breakdown shows uncached input when both input counters are available.
Zero in a slice means zero published increment within that slice. A
session's start and observation times describe log coverage. A session
with explicit activity contributes counter increments only inside the
overlap of its recorded step and the coordinator's corresponding step.
Unmarked native sessions use the coordinator's phase intervals.

Record the native ID and assigned work of each worker when dispatching it.
Compare that list with the imported sessions before publishing a phase
summary. For a retrospective audit, repeated `breakdown --rollout FILE`
includes explicitly selected missing sessions in a separate read-only result.
It rejects a duplicate ID and preserves the saved ledger and exports.

Record the actual activity of each native worker or reviewer when its session
UUID is available. Use a captured timestamp with `--at` if the controller
records the event shortly after it happened.

    python3 scripts/research.py verifier-phase /absolute/run agent-start 4 --session "$AGENT_UUID"
    python3 scripts/research.py verifier-phase /absolute/run agent-end 4 --session "$AGENT_UUID"

Each session has its own intervals. The workbench intersects them with the
coordinator's matching Step 1–7 windows, sums closed overlaps per session,
and marks intervals still open at capture. Record the end of the assignment
before reusing a native session for a different manuscript so its later
counter increments stay outside the current run. The offline phase snapshot
preserves the measured durations and counter windows at export.

When intake begins before there is a run directory, capture the UTC time at
that moment. Once the run exists, pass the saved timestamp as
`start 1 --at "$STEP1_START_UTC"`. The working marker ledger is
`work/verifier-phase-events.jsonl`. Each line supplies integer `step`, `event`
(`start` or `end`) and timezone-aware ISO `at`. Only closed intervals contribute
to the elapsed sum. The live view shows an open interval through the latest
recorded activity. Its elapsed value advances on a new observation or
command heartbeat. A terminal report or an expired heartbeat clears the
running indication. The offline report measures open intervals at capture.
Closed wall time follows the coordinator's timeline during parallel work.

Import counters explicitly from an authorized local native Codex rollout.
Identify the actual thread that did the work. For a reviewer who worked on one
step, bind its own rollout to that step. Repeat the import as the native log grows.

    python3 scripts/research.py verifier-phase /absolute/run import-codex /absolute/rollout-TIME-COORDINATOR_UUID.jsonl
    python3 scripts/research.py verifier-phase /absolute/run import-codex /absolute/rollout-TIME-REVIEWER_UUID.jsonl --step 3

Use the original local filenames ending in each native session's UUID. The
importer checks that ID against the session metadata and saves only whitelisted
counter values, timestamps, provenance and step bindings. It can import several
rollouts as arguments. By default a rollout applies to all steps with recorded
intervals on its first import. Use repeated `--step` flags to set the session's
exact scope. Reimporting a session extends its observations under the same ID
and keeps its current scope unless step flags are supplied.

The token total for a session and interval is the difference between its final
cumulative observation in `(start, end]` and the last observation at or before
the start. A new session can establish a zero baseline when the first native
request delta agrees with the initial cumulative reading. Adjacent intervals
count a boundary update once. Concurrent sessions contribute their own
counters. Input, output, cache and reasoning counters are reported as observed
fields. The displayed total uses the native total counter. Counts cover
publications of meter updates in the recorded window and the explicitly
imported sessions. Missing baselines, absent observations and reset counters
yield unavailable usage for the affected session and interval. If a subtotal
omits such an interval or session, the panel marks it partial.

Each new Verifier export with observations includes a manifest-bound
`phase-metrics.json` snapshot and shows that same snapshot in its offline
`report.html`. The snapshot identifies its capture time and the observation
boundaries used for each count. Its open markers remain open in that archive.
To include a closed Step 7 measurement, finish and check the delivery attempt,
record its end, then create a fresh delivery from the same acceptance receipt.
Acceptance and proof status follow their saved evidence.

## Per-node progress and the dependency workbench

Verifier opens directly on an interactive dependency graph and node inspector.
Edges run from prerequisites to conclusions. Context links are dashed and do
not become proof assumptions. Missing dependencies stay visible as external
placeholders; cycles and duplicate IDs are diagnosed. Controls provide pan,
zoom, fit, selected-node focus, minimap navigation, direction, upstream/downstream
highlighting, node search and SVG export. The complete graph stays intact when
filters dim nonmatching nodes; the node palette/table lists exact matches.
Keyboard users can Tab to nodes and activate them with Enter/Space, pan with
arrow keys on the canvas, use +/−/0, and close the expanded view with Escape.

During an authorized verification session, first freeze an inventory/report
checkpoint with stable node IDs and exact dependencies. Record partial nodes
honestly (`unresolved` rather than an invented proof status). Use its artifact
ID as the progress subject:

    python3 scripts/research.py progress /absolute/run \
      --node L-EXAMPLE --subject CHECKPOINT-ID \
      --phase translation --message "Comparing the exact hypotheses with the source" \
      --session ACTUAL-SESSION-ID

Record each meaningful transition (translation, proof, review, build, waiting,
completion or failure). For a real command, attach the same binding:

    python3 scripts/research.py command /absolute/run \
      --node L-EXAMPLE --subject CHECKPOINT-ID --kind lean-build \
      --cwd /absolute/lean-project --bind PROOF-ARTIFACT -- lake build Module

Use the actual existing `--bind` proof/source artifacts required by the command;
node progress does not replace them. Unknown nodes, absent subjects and changed
subject bytes are rejected before spawning a process. A command can also remain
project-wide when it covers the entire project. End a phase with `--state
completed` or `--state failed`; these mean the announced step ended, not that
the mathematical node passed. Agent phase reports expire after 120 seconds;
only actual fresh process heartbeats count as executing. Publish meaningful
observations, not fabricated model heartbeats or hidden reasoning traces.

`live/nodes.json` retains the latest observation for each node, grouped by exact
frozen subject (up to 16 recent subjects; full event history remains in
`live/events.jsonl`). The observer requires matching run, input hash, subject ID
and subject hash. A newer checkpoint does not inherit an old checkpoint's
activity or acceptance. Rebind subsequent work to the new subject. Multiple
agents/processes can report distinct nodes without overwriting each other's
latest node observations. The global activity bar is the latest overall report,
not a census of all parallel processes.

The inspector keeps statement fidelity, model fidelity, original written proof,
Lean status and recorded formal-evidence acceptance separate. Missing proof
information is unresolved; a replacement Lean proof cannot clear a known
manuscript proof gap. Background items and explicit scope exclusions are not
counted as completed mathematical proofs. Human review remains independent.
Historical runs without node telemetry show their existing evidence and an
explicit absence of live observations; no progress is fabricated retroactively.

Prover uses the same graph navigation for candidate claims, with purple
candidate status rather than Verifier acceptance. Its version picker and
obligations stay bound to the selected candidate. Collector provides category,
status and rating facets plus source support/limitations and query bounds.
Writer offers frozen/working versions, PDF zoom and optional same-page-number
linking, actual diff counts and direct navigation to unresolved acceptance checks.
Page-number linking does not assert semantic correspondence between documents.
Writer's author memory is available at `/writer/?memory=1` and within a Writer
task. Each preference shows its scope, paired source excerpts, actual candidate
checkpoints where it was applied and its change history. Revoking a preference
removes it from future tasks' memory snapshots. For an isolated Writer profile,
launch the workbench with `--author-memory-profile /absolute/profile.json`.

## Synchronization and boundaries

The browser uses SSE revision notifications, automatic reconnect and a
three-second polling fallback. New runs, checkpoints, reviews, exports,
search/library records, eligible working files and command output are observed.
Pause/resume, manual refresh and connection-loss states are explicit.
Searches, selected task and proof-node selection survive routine updates.
Verifier updates execution, phase counters and node activity in place.
The graph and paper reader stay mounted when working files or other runs change.
A Verifier link with an exact run opens that workbench directly while the
library context loads in the background. Automatic catalog refreshes occur at
most once every ten seconds on a focused run.
In Verifier's paper comparison, the browser retains PDF page position and zoom,
plus vertical and horizontal Lean scroll positions through refreshes and SSE
updates. Restoration requires the same run, node, source hashes and Lean
declaration range. Opening a different node or declaration takes the reader to
that selection. Positions survive a browser reload within the same tab.

The first research request asks for `?view=workbench`. It receives file identities
and the evidence fields used by the active research tools. The file inventory,
full audit descriptions and run history are fetched when their tabs open. Each
auxiliary response names the same saved run snapshot. The full run endpoint and
original receipts remain compatible with existing tools. In Verifier the graph
loads the selected node's Lean snippets separately, and the comparison loads
the selected full Lean file. Continuous PDF page images load at the viewport
or shortly before they enter it.

The server caches saved task views by run and recorded version. Each view
tracks the files it consumed. A live update refreshes that run's activity,
working files or event timeline while reusing the saved evidence and the
PDF–Lean index. A new checkpoint is visible on the next detail request, even
within the interval between SSE notifications. File identity and the recorded
hash govern reuse of parsed evidence and individual Lean or PDF files. The
problem catalog combines cached task relationships with fresh activity.
Downloads, PDF renders and Lean snippets still verify their frozen bytes
before serving them.

Legacy in_progress alone is never displayed as active execution. An exported
candidate remains a candidate; formalization completion, original proof quality,
literature novelty and human approval retain separate states. Failed earlier
reviews remain visible as version-bound historical records.

The HTTP interface reads research records without changing them. The Writer
memory revocation endpoint updates only the configured local author profile and
requires its own loopback origin. Files must remain inside a known run, pass
display-manifest membership and match the recorded hash for frozen evidence.
Traversal, symlinks, unknown files and foreign Host/Origin headers are rejected.
Research HTML/SVG previews are sandboxed. Assets are served locally with the
pinned KaTeX and font licenses and provenance in `web/vendor/katex/`.

PDF page previews use installed Poppler (pdfinfo/pdftoppm), with a page-at-a-time
image cache under ignored .runtime/pdf-previews. They do not modify source PDFs.
If Poppler is absent, the page shows the limitation and keeps the original
PDF open/download actions. Working-file previews remain explicitly unreviewed.

Verifier's source reader also uses Poppler `pdftohtml` for positional text. It
reads numbered statement regions directly from a frozen PDF paired with the
exact TeX hash, retaining the printed labels, equations and typography. Original
candidate auxiliaries and unnumbered prose receive no invented PDF numbers.
Unnumbered source prose uses its located original PDF paragraph, explicitly
marking surrounding context when a claim occupies only part of the paragraph.
The numbered-item filter uses actual printed PDF labels when available.
Lean snippets are actual declaration bytes from the hash-bound project version;
the statement and proof body are displayed separately.

An archive may need a reviewed location when automatic PDF matching cannot
identify the bounds. Store these in `projects/verifier/reader-locations/`
by PDF SHA-256. The index names the exact source and PDF hashes and keys each
entry by the hash of the TeX excerpt at the registered byte span. Its `first`
and `last` anchors are inclusive visual lines. Each anchor holds the physical
page number, the `top` value from `pdftohtml -xml -hidden -i -zoom 1.5`, and the
SHA-256 of one uniquely matching text item with whitespace collapsed. Validate
the start and end lines against the frozen PDF and excerpt when creating the
index. `context_excerpt` marks a line shared with surrounding text. A single
numbered equation can use `printed_equation` when its last anchor is the printed
parenthesized number itself. The server recomputes the regions from the PDF
layout and leaves unresolved anchors open on any mismatch. These navigation
records carry no mathematical or independent review verdict.

Definition cards distinguish code completion and semantic correspondence.
Result cards add proof completion, compilation and proof correspondence. A
`faithful` original written proof is not a Lean-to-source proof correspondence
review. The current native path uses a passing review bound to the node's
`packet_id`/`review_id` and raw `node_verdicts` rows, with the exact current
source/excerpt hashes and complete mapped declaration name/file/hash/type
bindings. Every node also supplies its plural `expanded_type_fingerprints`
map, including singletons. The server projects these rows into frontend
`proof_correspondence`; see the [Verifier report-format reference](../.agents/skills/pmr-verifier/references/report-format.md)
for the raw contract. `different_valid_route` remains distinct from `faithful`.

The legacy compatibility path uses a node's `lean_proof_fidelity` record with a
current passing report review, matching `source_sha256`, `proof_sha256`,
`lean_sources` and `type_fingerprints`, and an explicit
`<node-id>:lean-proof-correspondence` checked item. That legacy record is not
mandatory for the current native path. Neither display path replaces the
Verifier acceptance audit or permits filling a missing reviewer judgment.

The newest checkpoint is the current research view. A different earlier export's
acceptance is retained as historical evidence and never applied to newer bytes.
Research HTML, XHTML, SVG and other file responses all receive an opaque sandbox;
only the repository's own frontend assets use the application origin.

Run the [automated browser regressions](../tests/BROWSER-REGRESSIONS.md) for
changes to the reader, live synchronization or run transport.
