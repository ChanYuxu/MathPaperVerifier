# Run directly from Python

No conversational Codex session or desktop app is required. A user-written JSON
request and a Python invocation start the same controller used by the Codex Skill.
The program calls the configured `codex exec` for mathematical and review jobs,
then checks, merges, reworks and delivers their results. The chat does not drive
the intermediate stages. The detached executor needs no continuing chat.

For a new installation, [initialize the shared workspace](../README.md#prepare-a-workspace) first.

## Select an execution phase

```sh
./mpv web --formalizations "$HOME/MPV/Data/Formalizations" --port 0
./mpv plan --request /absolute/request.json --until formalization
./mpv start --request /absolute/request.json --run /absolute/new-run --until formalization --detach --port 0
./mpv resume /absolute/new-run --until verification --detach
./mpv publish /absolute/new-run --detach
./mpv verify /absolute/new-run
./mpv export /absolute/new-run --output /absolute/new-export
```

The first command opens a standalone local workflow. The remaining commands
illustrate optional CLI checkpoints. Wait for each checkpoint, examine its
status and continue only with the same bound runtime. For the complete pipeline
omit `--until` and skip the intermediate invocations. A partial candidate is
not an independent verdict. For external code see the [example](../examples/external.request.json).
Authorize Lake execution explicitly after inspecting its provenance. To save
interim work use `./mpv snapshot RUN --output NEW_DIRECTORY`. See [handoffs and
failure handling](../.agents/skills/math-paper-verifier/references/stages.md).

## Prepare the local environment

Use a complete repository checkout: controller code, Skill, specification and
hash-bound vendor files are required. Python 3.11 or newer is needed.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/python run.py doctor
codex login status
```

Install/authenticate the Codex CLI if unavailable; `codex login` is an explicit
setup step, never a task the controller silently performs. Lean/Lake and Poppler
must also be installed. Prepare a pinned Lean project and shared packages in the
managed formalization workspace (`Data/Formalizations/manage.py new` in the user's
workspace). Worker directories are disposable branches, not canonical Lean bases.

The CLI uses its own local login/provider configuration, optionally selected by
`CODEX_HOME` and `codex.profile`. Its configured account/provider supplies the
quota. Python does not obtain a model allowance from a parent chat, and credentials
are not copied into requests, reports or ZIPs. Supply an absolute executable path
when a terminal's PATH does not include Codex; a command name on PATH also works.

## Model and capacity

New tasks without a selected model or profile use `gpt-6.2-sol` with
`reasoning_effort` set to `high`. This overrides the desktop's reasoning setting for
these workers only. `max` can increase the latency and cost of individual turns.
There is no automatic fallback to a weaker model. A request can select another
model or effort, for example `"codex": {"reasoning_effort": "max"}`. With a
different model, specify its effort if the frozen CLI setting is unsuitable.
A named `codex.profile` keeps its model and effort unless explicitly overridden.
Precedence is base settings, selected inline profile, separate profile file,
then request overrides. Resumes read the frozen request of the existing run.

Use the [fresh template](../examples/fresh-paper.request.json) **only** with a
blank managed scaffold. With no explicit concurrency setting, this profile
uses available logical CPUs bounded to 3–8 slots. A deliberately selected
`prompt-paced` profile or continuous author mode defaults to 12 workers.
Standard runs default to three. Set `workers` and `process_workers` to respect
the available resources and provider limits. Slots are ceilings, not launch counts.
Worker profiles are resolved when the controller freezes the CLI settings.

```sh
./mpv plan --request /absolute/task.json
```

`plan` checks request fields and resolves local paths. It creates no run. Its
Codex fields describe project overrides. A null field is left to the frozen
CLI configuration. Model availability, account access, final input freezing
and proof acceptance cannot be established by this preview. No model call is
made by `plan`, `doctor`, `schema`, `status` or `verify`.

## Write the request

Copy and edit [the whole-paper template](../examples/whole-paper.request.json).
Replace its source and Lean paths with real absolute paths. `entrypoint`, `pdf`
and extra `files` are relative to `source_root`. A `null` packages directory uses
the Lean project's existing `.lake/packages` when available. `pdf: null` permits
work to proceed but leaves visual source verification open. Strict delivery
needs the designated rendered edition and other required evidence.

The same request supports `whole-paper`, `scoped` and `revision` tasks, role/tool
replacements, concurrency and runtime checkpoints. See the
[parameter and failure contract](../.agents/skills/math-paper-verifier/references/request.md).
Inspect the exact normalized schema with:

```sh
.venv/bin/python run.py schema
```

Unspecified fields are expanded before validation/freezing. The template selects
the real `codex.exec` backend; do not select test fixtures for manuscript work.
There is no default total token limit. A timeout, missing source, unresolved
judgment or stopped runtime is never converted into mathematical acceptance.

Execution defaults to a paper-sized author batch (`execution_granularity: "paper"`),
continued author sessions (`continuous_authors: true`) and controller-owned
incremental checks (`incremental_checks: true`). Select `section` for larger
independent branches. Each
definition, statement and inference still has separate evidence and review
requirements. See [batching and cache rules](../.agents/skills/math-paper-verifier/references/incremental-and-batches.md).
The previous node-level strategy remains available for diagnosis; final
uncached builds, kernel replay and historical isolation use the same criteria.

For a fresh whole-paper run with a blank managed Lean scaffold, set
`"fresh_manuscript": true` in the same request JSON. The controller starts
one Lean author alongside intake review and source registration. The author
keeps working through graph clearance. The program extracts bindings and
dispatches eligible checks from separate snapshots. See the
[author protocol](../.agents/skills/math-paper-verifier/references/continuous-author.md)
and [scheduling model](ARCHITECTURE.md).

## Start and monitor

```sh
.venv/bin/python run.py start --request /absolute/task.json --run /absolute/new-run --detach --port 0
.venv/bin/python run.py status /absolute/new-run
.venv/bin/python run.py timings /absolute/new-run
```

Choose a new run directory outside the manuscript root. The first command returns
one JSON document containing the engine PID/log and actual local observer URL.
The detached Python executor continues without further chat messages or shell
stage commands. Open the returned URL to read live progress and evidence.
`--port 0` selects a free port. Omit `--port` to omit the HTTP observer.

Omit `--detach` to keep execution in the foreground. With `--port 0`, the observer
starts before the first stage; its URL is emitted immediately as an
`observer_started` JSON event on stderr. Stdout remains one final result document.
The observer remains available after execution; its PID is in `server.json`.
Stop that process when it is no longer needed.

```sh
.venv/bin/python run.py pause /absolute/new-run
.venv/bin/python run.py resume /absolute/new-run --detach
.venv/bin/python run.py verify /absolute/new-run
.venv/bin/python run.py serve /absolute/new-run --port 0
```

Inspect saved job errors and process stderr before resuming. A failed
component blocks jobs that require its receipt. Independent ready work can
still finish and publish before the executor reports the unresolved failure. Missing login,
unavailable dependencies or runtime sandbox failures need an environment fix;
the program does not ask an absent outer chat to perform pipeline commands.
An outer restrictive OS sandbox may prevent Codex from creating its own sandbox.
Use the authorized host launch mechanism, keeping worker sandboxing enabled.
Changed source/code/component pins need a new run, optionally with an exact old
checkpoint as baseline. Successful execution is distinct from the paper's
mathematical verdict and human review.

`timings` reports observed wall time, paired-clock suspension, ready-task queue
time, the longest measured dependency chain and child process activity. Older
checkpoints may have gaps in measurement. `workers` limits ready jobs and
`process_workers` limits direct controller subprocesses. Use
`compare-bindings /absolute/old-run /absolute/new-run` to inspect changed
manuscript bytes, policy files, scope and component pins. Exact evidence still
has to pass its role-specific reuse checks.

When all mathematical checks have committed and only report generation fails,
an eligible presentation-only fix can preserve that exact mathematical epoch:

```sh
.venv/bin/python run.py recover-report /absolute/failed-run --new-run /absolute/new-report-run --detach --port 0
```

The program refuses incomplete checks or changed mathematical code, policy,
components, tool pins or frozen inputs. It retains original attempts, findings,
identities, usage and timings, then reruns the report, independent final review,
acceptance and extracted-archive reproduction. The original run is untouched.
This is report recovery, not a new whole-paper performance measurement. See
[the recovery contract](../.agents/skills/math-paper-verifier/references/report-recovery.md).

The run's `artifacts/` ledger contains the committed delivery: offline
`report.html`, Lean source ZIP, machine/independent-review receipts and
reproducibility records. The observer exposes exact-version report downloads.
These outputs are identical whichever launcher was used.
When Node and the repository's Playwright development dependencies are present
at creation, the detached controller freezes the browser driver and checks both
the pre-acceptance reader and the final report offline. The delivery includes
the final display receipt, including continuous PDF pages and navigation between
the source and Lean when both are available. The browser also downloads the ZIP
and checks the bytes against the final archive. The standalone HTML needs no
browser automation dependencies.

## Equivalent entrypoints

- `.venv/bin/python /absolute/MathPaperVerifier/run.py ...` works from another
  directory and uses the Python interpreter explicitly chosen by the user.
- `./mpv ...` is a convenience wrapper selecting this checkout's `.venv` when
  available, then delegating to `run.py`.
- After `.venv/bin/pip install -e .`, `.venv/bin/python -m mathpaperverifier ...`
  and the installed `mpv` command use the same `cli.main` and workflow. Keep the
  complete checkout available; a standalone wheel without specification/vendor
  assets is not a supported deployment package.

Both foreground and detached execution keep the selected interpreter. The
launcher verifies the frozen code and vendor files against the current release
and starts the executor and observer from the run's own controller snapshot. The native worker's
instructions and tool paths then use that same snapshot. Workers receive
self-contained task packets. Authors may continue their
own controller-assigned native CLI sessions; reviewers use fresh sessions.
Workers never resume the caller's Codex conversation.
