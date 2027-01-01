# Native research records

All examples are run from this repository. Replace illustrative absolute paths
and IDs with actual returned values. The active Codex session supplies the
mathematics; this tool has no LLM client or API backend.

## Inputs, working copies and checkpoints

```text
python3 scripts/research.py new prover --input /absolute/path/problem.json --max-rounds 2
python3 scripts/research.py new writer --input /absolute/path/tex-project
python3 scripts/research.py list prover
python3 scripts/research.py status /absolute/path/to/run
python3 scripts/research.py checkpoint /absolute/path/to/run --file /absolute/path/output.json
python3 scripts/research.py round /absolute/path/to/run --file /absolute/path/research.json --review REVIEW-ID
```

Use `--workspace` with `new`/`list` to select a nondefault workspace. JSON problem
input can be flat or a Collector's `problem` wrapper. A single text file's entire
text is the Prover target. A folder is frozen as a project, not heuristically
reduced to one theorem. Snapshots omit Git, package/build caches, workspace data
and credentials; symlinked input must first be supplied as explicit real files.
Choose an output workspace outside the input tree.

`new` freezes original input and the current role's rules/resources exactly once;
`work/input/` is the editable copy. `checkpoint` accepts a file or directory and
records it immutably. The record's `sha256` is SHA-256 of the sorted compact UTF-8
file manifest with a trailing newline; each manifest file hash covers raw bytes.
`round` accepts one JSON completed-round object; Prover enforces its original
target, claim DAG, retention of historical obligation IDs/statements and an actual
independent challenge bound to those exact bytes. Save a checkpoint first,
record its independent challenge, then complete the round with `--review`.

## Writer author memory

Each new Writer task freezes the current author profile in
`work/author-memory.json`. The run creation record binds its revision and digest.
The default local profile lives in `projects/writer/workspace/author-memory/`.
Its examples stay outside the portable delivery evidence. Use
`--author-memory-profile` for an isolated profile and `--without-author-memory`
for a comparison task.

```text
python3 scripts/research.py writer-memory capture "$run" --before input --after /absolute/author.tex --author-source 'Actual author edit locator'
python3 scripts/research.py writer-memory finish "$run"
python3 scripts/research.py writer-memory recall "$run" --stage introduction --query 'main result scope'
```

Use a frozen checkpoint ID as `--before` when the author revised that version.
`capture` records the prior and returned TeX and author attribution. `finish`
learns pending edits at handoff and is safe to repeat. Writer's export command
also runs `finish`. Use `writer-memory use` with the actual candidate's checkpoint
ID and a concrete description of the preference's effect. The workbench and
`writer-memory list` show past uses. Revocation excludes the rule from future
snapshots and retains its source and adoption history.

For the complete handoff of a newly written paper, add
`--completed-new-paper PAPER-ID` to the Writer export. Keep the paper ID
stable across versions and runs for that manuscript. The export records the
identity and exact subject once. Every third distinct paper triggers an author
memory evidence review. The profile retains the counted exports and each
review's findings under `maintenance`. If learning stops after the export is
saved, repeat `writer-memory finish` on that run to recover the same count.
Use `new --synthetic` for test fixtures; synthetic and real libraries cannot mix,
and synthetic evidence never becomes a verified mathematical result.

New real Verifier tasks require an explicit scope and proof-route policy:

```sh
python3 scripts/research.py new verifier --input /path/to/paper --verification-scope whole-paper --proof-route required
python3 scripts/research.py new verifier --input /path/to/paper --verification-scope scoped --target 'Reproduce the proof of Theorem 4.2 using its prerequisites' --proof-route required --proof-route-id thm:main
```

Use `--require-source-id` only for known stable IDs. The task is saved as
`rules/verification-task.json`, bound to the frozen input and creation event.
The Step 1 skill reference `references/intake-tools.md` documents
`verify-bundle`, `pdf-pages` and the Verifier freeze options. For a handoff,
`new verifier` checks the selected input against the verified bundle and
retains the supplier's manifest under the run's rules.
For a scoped task requiring named original proofs, repeat `--proof-route-id`
for the complete known set. These IDs must also occur as mathematical proof
nodes. Their prerequisites can use existing checked Lean evidence and need
their original route reproduced only if it is part of the authorized scope.
Preflight, review packets and exports use that record, and conflicting report
metadata is a diagnostic. Older runs without a task file retain their saved
route policy. `projects/verifier/start --run RUN --dry-run` shows the same frozen
skill, input and current report reference as the workbench resume prompt, without
starting Codex. A policy or scope change authorized by the user starts a separate
intake and can reference earlier evidence.

Frozen `rules/.agents/skills/` retains the repository layout and links to its
own frozen `rules/docs/RECORDS.md`. `rules/record-tool.py` preserves the exact
record-tool source as audit evidence; invoke the active repository's helper,
not this archival source copy. Continued work uses the frozen instructions,
not a silently substituted current skill version.
New runs also freeze the shared pipeline and local-research-library references.
Older frozen rules are historical and are not retroactively replaced.

For Step 2, generate bound excerpts with `source-span`, check the frozen
inventory and typed graph with `verify-graph`, and compare two graph checkpoints
with `graph-impact`. See the [Step 2 intake and graph reference](../.agents/skills/pmr-verifier/references/inventory-tools.md).

For Step 3, use `interface-ready`, `interface-prepare`, `interface-backtranslate`
and `interface-accept`. See the [interface reference](../.agents/skills/pmr-verifier/references/interface-tools.md).
For Step 4, `interface-check` verifies take and completion. `proof-branch`,
`proof-preflight` and `proof-handoff` record scoped proof evidence, independent
review and integration for the Step 5 report. See the
[proof tools](../.agents/skills/pmr-verifier/references/proof-tools.md).

For Step 5, `lean-check-plan`, `lean-check-run` and `lean-check-handoff`
freeze the project check scope, execute the actual Lean checks and bind the
independent review to the Step 6 report. See the
[Lean check tools](../.agents/skills/pmr-verifier/references/check-tools.md).

For Step 6, use `review-packet` for the whole report and `acceptance-check`
for the independent review and decision. For Step 7, use `deliver` and
`verify-delivery` with the saved acceptance receipt. See the
[acceptance tools](../.agents/skills/pmr-verifier/references/acceptance-tools.md)
and [delivery tools](../.agents/skills/pmr-verifier/references/delivery-tools.md).

For Verifier inventory/report preparation, `preflight RUN --subject ARTIFACT-ID
--phase inventory` checks current metadata/source bindings without requiring
proofs. `--phase final` additionally inspects actual saved evidence gates. It
returns `acceptance=false`, writes no run events and exits 2 on diagnostics;
it does not run Lean or replace a native review. See
[pipeline workflow](PIPELINE-WORKFLOW.md) for ordering and change-impact rules.

`--session` defaults to the actual `CODEX_THREAD_ID` when present. Otherwise pass
the actual native thread/agent ID. Never invent IDs to satisfy a gate. The tool
checks distinct IDs and bindings, not the truth of a claimed identity.

```text
<workspace>/runs/<ROLE-time-ID>/
  run.json             Atomic commit marker, budgets, hashes and event chain
  input/               Frozen source files
  rules/               Frozen selected skill, references and project instructions
  work/input/          Editable source copy
  artifacts/           Immutable checkpoints, source evidence and work packets
  rounds/              Immutable completed-round JSON
  reviews/             Actual independent review outputs and hash bindings
  commands/            Actual argv, exit status, bound inputs, stdout and stderr
  exports/             Immutable portable handoffs with their own file manifests
```

Run data are Git-ignored. Locking and atomic `run.json` replacement serialize
commits. An interrupted operation may leave an unreferenced immutable directory;
it is not accepted evidence and must not be silently adopted or deleted. Hash
validation rejects changes to previously committed input/rules/artifacts. The
editable working copy can change freely within task authorization.

Checkpoint manifests live in `RUN/run.json` under `artifacts[ID]`; they are not
placed inside each checkpoint directory. Compare its actual relative-file map
and `sha(encoded(files))` with that record. Export bundles additionally carry
their own `manifest.json`.

## Independent review

```text
python3 scripts/research.py review-packet RUN --subject SUBJECT --evidence-artifact SOURCE
```

Give that packet and the actual frozen files to a fresh native Codex reviewer.
Save the complete returned JSON without editorial alteration:

```json
{
  "subject_sha256": "exact subject manifest hash returned by review-packet",
  "evidence_hashes": {"SOURCE-ID": "exact evidence manifest hash"},
  "verdict": "passed",
  "summary": "What was actually checked and the supported conclusion",
  "checked_items": ["Exact source statement and scope"],
  "issues": []
}
```

Here `evidence_hashes` contains only the separately supplied artifact-ID to
manifest-hash bindings, exactly matching `--evidence-artifact`. With none it is
`{}`. Keep detailed file/input/instruction hashes in a separate field such as
`audited_file_hashes`. If a genuine reviewer returns an incompatible format,
preserve its original output and ask that same reviewer for an explicitly
documented format clarification of the unchanged subject. Do not alter its
mathematical verdict or invent another independent review.

Verdicts: `passed`, `rejected`, `quarantined`, `needs_work`, `inconclusive`,
`ready_for_verifier`. Passing reviews need actual checked items and no
critical/major/blocking issue. Prover challenges also require
`checked_claim_ids` equal to the exact candidate claim set. Bind all original
source evidence artifacts and include their hashes in the raw review output.

```text
python3 scripts/research.py review RUN --subject SUBJECT --file /absolute/path/review.json \
  --session ACTUAL-REVIEWER-ID --evidence-artifact SOURCE
python3 scripts/research.py export RUN --subject SUBJECT --review REVIEW-ID
```

The export subject must contain exactly one JSON file. A Writer document folder
is a separate immutable evidence packet: the subject is a single JSON descriptor
that binds its artifact ID, manifest hash and file map. Review the descriptor
with the exact packet and additional evidence; the export copies them under
`evidence/<artifact-ID>`. A folder with one JSON plus PDFs/TeX is not a single-file
JSON subject. Bind and inspect the intended layout before final review.

A review's subject hash cannot be reused after an edit. Internal challenge does
not confer formal acceptance. If the reviewer is unavailable, retain pending
evidence; do not replace it with a self-review or fabricate a passing result.
A new review requires a fresh reviewer session; replaying the identical saved
review is idempotent recovery. One challenge can complete only one Prover round.

## Collector Store and search ledger

```text
python3 scripts/research.py collector-commit RUN --subject CANDIDATE --review REVIEW-ID
python3 scripts/research.py search-record RUN --file /absolute/path/search.json
```

The exact candidate must pass independent review and all referenced source
artifacts must be in that review's evidence bindings. The Store deduplicates
canonical keys and preserves immutable revisions. `problems.json` is the atomic
authority: each entry names a full immutable `revision_path` and SHA-256;
`problems/<category>/<id>.json` is the readable current projection. A crash after
catalog commit can leave that projection stale; `doctor` reports it and the
committed revision supplies recovery evidence. Never infer a mathematical
decision from an unreferenced revision file. No original platform Store is used.

Search JSON contains `mode`, `queries`, `coverage`, `stable_rounds`,
`frontier_closed` and `complete`. Each query has `provider`, `query`, `status`
(`success`, `failed`, `bounded`, `exhausted`), `cursor`, `watermark`, `seen_ids`
and actual limits/failure evidence. Failed calls preserve earlier cursor and
watermark. Version/content hashes belong in the observations. Baseline completion
needs a closed configured frontier, at least two stable successful rounds, no
failed/bounded active query and `synthetic` false. This is recorded search
coverage, not an exhaustive-literature or theorem-openness certificate.

## Commands and actual build evidence

```text
python3 scripts/research.py command RUN --cwd /absolute/path/lean-task \
  --kind lean-build --bind /absolute/path/Proof.lean --timeout 300 -- lake build Module
```

The `--` separates the process argv from helper options. No shell interpolation
occurs. Each attempt stores stdout/stderr, actual return code, before/after
hashes and timeout; a failed process returns nonzero. All `--bind` paths are
exact existing files. Bind proof/audit/config files explicitly. A receipt proves
what process ran, not that the command was sufficient or mathematically valid.
Native reviewers inspect its relevance and output. A command interrupted before
registration remains unaccepted evidence; rerun only when safe and authorized.

Kinds: `other`, `lean-build`, `lean-type`, `lean-axioms`, `lean-trust`,
`lean-clean-build`, `lean-kernel-replay`, `lean-project-build`,
`lean-dependency-audit`, `lean-placeholder-scan`, `tex-build`, `pdf-render`.
Verification exports remain false
when required actual receipts, source/model reviews or final independent review
are missing. Defects in the current original proof separately block the paper
correctness flag. A pending external axiom keeps results
conditional. See the Verifier skill's report format for the node schema.

## Export, budgets and continuation

Exports use `pmr-codex/1` and include original input, current subject, frozen
rules, all accepted evidence/commands, assessment and a raw-byte file manifest.
They are portable packages; verify every manifest entry before use. Their schema
is explicit and does not claim byte-level compatibility with old platform v1
artifacts. Inputs and all historical evidence remain in their original project.

Prover export requires full exact-target proof/counterexample and a current
independent challenge. New Verifier runs freeze `verification_policy=strict`:
all original source interfaces, proved mathematical dependencies, complete
project/pins, full build, declaration/axiom audits, source rebuild and kernel
replay are required for `strict_formalization_complete`. Published or pending
mathematical axioms cannot satisfy it. Original prose-proof correctness is
separate: a new valid Lean proof may leave `paper_proof_blockers` unresolved.
Legacy frozen policies are not silently upgraded or inherited as strict success.

New Verifier deliveries use `acceptance-check RUN --subject REPORT --review
REVIEW --save` and `deliver RUN --subject ACCEPTANCE`. The first command
freezes a version-bound `accepted` or `interim` decision. The second stages
the output, checks it and publishes it. `verify-delivery EXPORT` rechecks the
bundle. The saved reader includes the matching acceptance and reproduction
records. `deliver --lean-zip` adds and embeds the exact Lean source ZIP.
Use `export` with earlier Verifier record formats.

Verifier export always adds `report.html`, `correspondence.json` and
`change-impact.json`, including negative/incomplete status. When
`project_artifact` is supplied, its exact source
tree is included as `lean-project/`. The report must identify actual public and
private declarations, source mappings, implementation origins, independent
reviews and command receipts as described in the skill's report contract.
`report.html` embeds the matching source files, rendered PDF pages and evidence
for the interactive workbench. Open the single file in a browser offline.
Poppler renders the matching, frozen PDF during export. The reader reports
missing PDF pages and unresolved locators explicitly. Large check records are
compressed once per file hash and expand on demand with full-byte downloads.
The clean-build receipt records that project-local compiled proof outputs were
absent before the process. Help/version requests do not count as checks.
Placeholder scanning requires actual complete, current JSON with no forbidden
findings; use `scripts/lean_source_audit.py`. The declaration catalogue must
match the actual complete audit JSON stdout, cover private/unused constants,
and agree with mapped proof bytes, types and axioms. For Verifier work, use its
`references/report-format.md` (included in that role's frozen skill).

Generate that catalogue with the bundled environment extractor, rather than a
handwritten target list:

```text
python3 scripts/lean_environment_audit.py /absolute/path/lean-task RootModule \
  --receipt-dir /absolute/path/evidence/lean-environment
```

Its stdout is the complete `pmr-lean-declarations/1` JSON. Run it through the
`lean-dependency-audit` command wrapper and bind all current project Lean/config/
pin files, this Python script and `scripts/lean_environment_audit.lean.in`.
It builds and imports every discovered local module, including modules absent
from `RootModule`'s imports. It records actual declaration types, proof/definition
bodies, direct dependencies, transitive axioms, owning module indices, private/
unsafe/partial flags and source hashes. It fingerprints the compiled parts of
external modules resolved by the actual Lean search path. The fingerprints
cover imported local path dependencies as well as packaged dependencies.
Raw generated Lean, tool versions,
executable hashes, process argv, exit codes and stdout/stderr stay in the receipt
directory, which must be outside the audited source tree. The default receipt
location is temporary; select a durable location for final evidence.

After validating the actual Lean output, the catalogue losslessly archives
`body_expr_repr` values larger than 65,536 UTF-8 bytes. Those rows have
`body_expr_repr: null` and a `body_expr_archive` object with `encoding:
"gzip+base64"`, `original_utf8_bytes`, `sha256` and `data`; gzip uses level 9 and
`mtime=0`. Smaller strings stay plain. A null body with no archive still means
that the declaration has no body. Use `restore_body_expr_repr(row)` from the
Python extractor to decode an archive: it verifies the original byte count and
SHA-256 before UTF-8 decoding. No proof text is truncated, and the original raw
extraction stdout remains unchanged in the receipt directory. Types,
fingerprints, declaration coverage, dependencies and axiom lists are unchanged.

The extractor currently supports root-relative module paths in pinned TOML
projects with an installed Elan toolchain (`ELAN_HOME` is honored). It fails
closed for Lean-language Lake configurations, unsupported module paths,
missing pins/toolchains, relevant source symlinks, failed processes or changed
source/config bytes. Excluded cache/workspace names are explicit in its output;
ordinary directories named `build` or `dist` are scanned. Ordinary imports plus
Lean's private environment view were checked with unused private declarations
under the pinned case toolchain; this is not a promise about every Lean version
or unsupported source layout. On a different toolchain, confirm that behavior
with an isolated negative fixture before relying on the catalogue. Extraction
success is not an axiom-policy verdict, a clean rebuild, kernel replay, source
fidelity or mathematical acceptance. Inspect the actual axiom lists and run the
separate source scanner; unused private axioms must still block strict success.

### Revision impact

```text
python3 scripts/research.py change-impact RUN --subject CURRENT_REPORT
python3 scripts/research.py change-impact RUN --subject CURRENT_REPORT --baseline OLD_REPORT --baseline-run OLD_RUN
```

The comparison reads frozen records and actual declaration evidence. The
default baseline is the latest distinct report exported before the current
checkpoint was saved whose revision review has cleared. It stays fixed when
that checkpoint is exported again. Exports from before this contract are
eligible historical baselines.
Use the explicit baseline flags to compare other checkpoints, including ones
in another run. Use `acceptance-baseline RUN --subject OLD_REPORT
--baseline-run OLD_RUN` and set `revision_baseline_artifact` in the report draft
to apply an explicitly bound baseline. The selected comparison feeds
`review-packet`, final preflight, `acceptance-check` and `change-impact.json`. It appears in
the standard HTML report. See the Verifier skill's revision evidence contract
for the independent review field.

The HTML is a derived presentation; inspect its actual rendered result and never
use its colors or recorded subject statuses as proof. Writer exports remain
draft/delivery packages with author approval pending. The run's frozen
acceptance catalog and current-manuscript verification have separate evidence
records. Collector export snapshots collection results; only
`collector-commit` writes the problem library.

```text
python3 scripts/research.py continue RUN --extra-rounds 2
./start prover --run RUN --prompt 'Continue the exact saved problem.'
python3 scripts/research.py doctor --workspace /absolute/path/workspace
```

No total-round cap is imposed when `--max-rounds` is omitted (`max_rounds=null`).
Use operational checkpoints to persist and continue full tasks. An explicit
`--max-rounds N` is a real user-authorized limit; preserve existing frozen caps,
stop at them truthfully and extend them only with user authorization.
For an uncapped run, `continue --extra-rounds N` introduces a cap at the current
completed count plus N. For an already capped run, it adds N to that cap.
Respect the user's exact/lower budget. `--max-seconds` is optional for creation; during
continuation it defines the new time segment. The helper checks completed-round
limits; the active agent must also stop its actual ongoing work at the user's
limit. Long commands have separate explicit timeouts. There is no invented
model-call count or hidden budget extension. Checkpoints remain saveable after
a round budget ends. A user-requested continuation is evidence of authorization
to add the specified budget, never to change the frozen target.
