# Live workbench validation

Initial release and enhancement pass validated locally on 2026-10-21. These are software and interface observations;
they do not re-certify a mathematical proof or publication priority.

## Required checks

- Full suite after the enhancement: 97 tests passed with `python3 -m unittest discover -s tests -v` (initial release: 88).
- Observer-specific suite: 25 tests, including actual streamed subprocess output,
  SSE updates, real Poppler PDF page rendering, expiry/failure/timeout handling,
  frozen log tamper rejection across cached commit transitions, invalid-record isolation, newer incomplete Writer reports, and workspace
  symlink isolation.
- `python3 scripts/research.py doctor`: ok, no reported problems.
- All nine first-party ES modules pass a module-mode syntax check; `git diff --check` passes.
- The four skill directories pass the skill-creator validator using an isolated
  PyYAML environment. No Python dependency was added to the observer.

## Actual interface observations

The four-stage residuum-germ case documented in REAL-MATHEMATICS-CASE.md is
attached by its exact stage-record.json. The browser shows its saved source
locators, full proof candidate, 40-item source/Lean index and five-page
clean/marked manuscripts. Historical activity is labelled as history.

- Collector: target/origin, accepted library, query scope, search and status filters.
- Prover: selectable 11-node graph, rendered mathematics and historical versions;
  old candidates do not inherit current challenge results.
- Verifier: numbered/background filters, source/declaration reader and exported
  HTML preview; the human-review boundary remains pending.
- Writer: W01-W40 matrix, unresolved filter, original clean/marked page images,
  page navigation and actual source diff.
- Pause/resume and server-disconnect/reconnect were exercised in the browser.
- Four explicitly synthetic workspaces were observed while four real harmless
  subprocesses emitted stdout. Logs grew without reloading and changed to a
  completed state after exit. These fixtures make no mathematical claims.
- All four role pages fit a 390-pixel viewport without horizontal document overflow.

## Independent review and evidence location

Fresh native Codex reviewers inspect frozen file-hash manifests. Earlier independent
reviews found concrete defects, retained as needs_work records. Fixes include
sandboxing all research file MIME types, metadata/path confinement, exact current
checkpoint selection, acceptance/version binding, robust long command telemetry,
and preserving completed command hashes and isolating malformed run field types. Revised bytes require a fresh review.
The current review result, exact source manifests, original run hashes,
subprocess receipts and browser observations are recorded separately under the
workspace's Data/Research/PMR-Codex-Frontend-Acceptance-20261021 directory.

## Enhancement observations

The second pass uses a separate evidence directory:
Data/Research/PMR-Codex-Frontend-Enhancement-20261021. Its exact source manifest
and fresh review remain separately identifiable from the first release.

- The existing Verifier case renders all 40 nodes and all 81 edges (78 proof
  dependencies, three context links). Selecting D-NORMALIZED retains its actual
  three prerequisites, including the two supporting mathematical lemmas.
  Graph/table switching, main-theorem filtering, search-to-focus and Escape
  from expanded graph view were exercised.
- Collector's rating filter returned zero matches, reset restored the actual
  problem, and both selected source records show support and limitations.
- Prover's graph has 11 nodes and 24 dependency edges. Selecting L-PROPAGATE
  displays its complete saved proof, with 2,346 rendered text characters.
- Writer's two actual five-page PDFs loaded; same-page-number linking advanced
  both to page two, and 150% zoom was applied to the clean page. Working mode
  selected work/final-delivery-v2 files with an explicit unreviewed warning.
  The frozen actual diff has 13 added lines and no deleted lines. W04 navigation
  narrowed the requirements table to one of 40 entries.
- An explicitly synthetic isolated Verifier task streamed two actual independent
  subprocesses. Both nodes appeared executing at once, and stdout was visible
  before receipts. SSE heartbeat updates preserved selection and camera. Exit
  codes 0 and 7 appeared as ended and failed while mathematical completion
  remained 0/4. No mathematical acceptance was manufactured.
- An unavailable exact-run deep link showed an error and no replacement
  research content. Choosing an attached task recovered the correct task.
- Verifier's new graph fits an actual 390-pixel viewport without horizontal
  document overflow. Collector and Prover reading layouts were also inspected
  at narrow widths; the original release's four-role mobile checks remain
  historical evidence rather than a new claim about every enhanced view.

Node-specific tests cover subject validation before process spawn, concurrent
observations, new-checkpoint isolation, input/hash mismatch, expiry-triggered
revisions, actual parallel output, frozen log hashes, malformed/symlink records,
invalid imported progress count types, and view-model separation of original-proof defects and formal evidence. Node.js
18+ is only needed for this pure JavaScript model test and optional syntax
checks; the observer itself remains Python-standard-library-only.

The first enhancement review identified two P2 UI defects: an inert Prover
follow checkbox and a retained baseline preview response-order race. Their
original needs_work report is preserved separately. Revised source centralizes
graph following and gives each preview an abortable request token plus a
separate rendering container; PDF metadata/error completion is also guarded.

The actual in-app browser then exercised
[the repeatable browser regressions](../tests/BROWSER-REGRESSIONS.md) against
the unmodified revised application modules:

- A fresh current-subject A phase changed the Prover caption and proof inspector
  from M-B to A with follow enabled. With follow disabled, a later A phase
  updated its graph observation while M-B stayed selected.
- A real held slow-a.txt request was closed before fast-b.txt opened. Releasing
  A left B's title, text and open/download paths intact.
- A real held slow-a.pdf metadata request was cancelled with Escape before B
  opened. Releasing it left B intact with zero PDF controls in its preview.
  Reopening the released PDF rendered its actual one-page image successfully.

The fixture server only creates synthetic records in a new empty directory;
it retains the observer's read-only HTTP routes. Local release files control
bounded response delays. It is an optional manual browser fixture, not part of
the production service. Revised-byte acceptance requires a fresh independent
review rather than reusing the earlier needs_work result.

A second fresh enhancement review found an unknown node-kind label being
interpreted as HTML inside the Verifier inspector. The label is now escaped;
invalid dates show a fixed text fallback, counts require bounded integers, and
metadata-derived counts use actual arrays. A new synthetic browser fixture
confirmed that the literal kind markup remained text with zero injected marker
elements; both nodes and their dependency remained visible. A malformed imported
progress count was isolated without replacing the task or granting acceptance.
The regression is retained in the manual browser recipe and automated tests.
The original needs_work review remains preserved; final acceptance is recorded
against a new exact source manifest and fresh native reviewer.

A third fresh review reproduced a pre-existing availability defect: a non-object
global live-command descriptor could crash the task-detail endpoint. The observer
and publisher now share command validation for IDs, confined paths, argument
lists and process IDs. Invalid global/node observations and timeline rows are
isolated; unknown metadata is not forwarded into UI state. A real browser check
with that malformed command retained both graph nodes, their edge and inspector,
and opened the execution tab normally. Automated HTTP checks cover the concrete
failure and malformed descriptor variants while preserving the frozen task.

## Runtime limits

The local service is read-only and uses Python 3.11+ on POSIX. PDF image preview
requires Poppler; if unavailable, original PDF download remains available.
No Windows compatibility or long-duration load test is claimed. Phase messages
come from the active native skill's progress protocol; private reasoning is not
exposed and an agent announcement is not a running-process heartbeat.
