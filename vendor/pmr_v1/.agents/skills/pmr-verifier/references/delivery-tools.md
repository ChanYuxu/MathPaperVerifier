# Step 7 delivery tools

Use the `id` of a saved [Step 6 acceptance receipt](acceptance-tools.md).
The program checks the receipt against its frozen report and review before
packaging. Both accepted and interim results retain their recorded status.

```sh
python3 scripts/research.py deliver "$RUN" --subject "$ACCEPTANCE"
python3 scripts/research.py verify-delivery "$EXPORT" --expected-manifest-sha256 "$MANIFEST_SHA256"
```

The first command builds in a temporary directory, verifies the finished
bundle and records it as an export. It returns `export`, `manifest_sha256`,
`manifest` and `delivery_check`. The second command is read-only. Use the
returned digest when checking a copied delivery. Exit 2 indicates a failed
integrity or binding check. Read `missing`, `unexpected`, `changed` and
`diagnostics` as present in the result. Correct the relevant source or
evidence input and deliver from the current acceptance receipt.

After a final delivery passes validation, Verifier removes redundant working
catalogues and abandoned export staging directories. On APFS it also shares
storage for identical process outputs while keeping their archived paths and
hashes valid. Interim deliveries keep their working files. The
`process_cleanup` result records the cleanup and any warnings.

Use `new verifier --no-cleanup` with the usual intake arguments to keep
process files for the run. Use `deliver --no-cleanup` or `deliver --cleanup`
with the usual delivery arguments to override the run's setting for that delivery.

The bundle contains the exact input and report, the archived Lean project,
`report.html`, `correspondence.json`, source evidence, revision comparison,
acceptance and assessment, reproduction information, and the recorded
commands and reviews. `manifest.json` binds the output bytes and the accepted
or interim subject. The checker verifies the embedded Lean files and PDF
location references, the report's version, and the archived evidence.

## Open and review the actual delivered reader

Copy just `report.html` to an empty directory and open it offline. Exercise
the dependency graph, module imports, Lean directory, continuous PDF and
check records. Pick a numbered item, check the page and declaration
highlight, then jump back from Lean to the paper. Check unresolved locations
and frozen excerpts where available. Match the review and reconstruction
instructions to the same version. See the
[reader checks](source-archive-and-workbench.md#reader-and-export-checks).

If phase metrics were recorded, close Step 7 after checking delivery and
refresh the native counters. Publish and verify a fresh export of the same
acceptance to include the closed Step 7 interval. Check that the archived
`phase-metrics.json` matches the standalone reader's statistics.
Use `deliver --lean-zip --reuse-reproduction EXPORT_ID` to refresh the report
after a successful reproduction of the same acceptance and source ZIP.
The program checks the prior bundle, the reproduction inputs and the archive
hashes before carrying forward the original execution receipt.

`reproduction.json` records the explicit build targets and any bound
rebuild/replay receipts. A runnable `replay_argv` also needs the replay adapter
and target list in the frozen bundle. Delivery archives the exact adapter
selected by the Step 5 plan and verifies its hash, including when the intake
rules contain an older adapter. A project with local path dependencies
needs access to those pinned libraries at the recorded layout. Review the actual
reproduction instructions and any reader notices. File validation and offline
navigation are separate from a new Lean execution or a mathematical judgment.

## Include a Lean source ZIP when requested

Add `--lean-zip` to `deliver` for an exact source ZIP of the frozen Lean
project, including its pins. Open `核查记录` in the standalone reader to
download the embedded ZIP. The checker compares every ZIP member and byte
hash to `lean-project/`.

## Run a fresh archive rebuild and replay

Freeze `new verifier --require-reproduction` with the other intake arguments
when the task asks for a separate clean reproduction. At delivery use
`--reproduce` to explicitly run the same gate without a prior requirement.

```sh
python3 scripts/research.py deliver "$RUN" --subject "$ACCEPTANCE" --lean-zip --reproduce
python3 scripts/research.py reproduce-delivery "$EXPORT" --expected-manifest-sha256 "$MANIFEST_SHA256"
```

Use `--dependencies-from WORKTREE` if the project has Lake dependencies.
The worktree must provide the exact configuration and pins. Local path
packages must remain accessible and the replay must see the same compiled
imports. Both commands accept a positive per-process `--timeout` in seconds.
They start from the archived ZIP when present or the frozen archive source,
create a fresh project build, check that the source/module map matches, and
run the actual replay against the same declaration and dependency coverage.

An official delivery with this gate publishes `reproduction-check.json`
and raw execution evidence. Read the passed receipt in 核查记录. A failed
execution stops publication and explains the failing stage. Use the actual
matching dependencies or address the recorded build issue before retrying.
The standalone reproduction command is read-only and returns its own JSON
result for the received bundle. An interim export can still show the
outstanding checks.

Apply the [recipient and layout guide](portable-delivery.md) when delivering
to another person or adapting a project layout. Verify any requested
launcher on its target platform and record its actual coverage. Keep the
paper's manuscript sharing scope separate from local evidence packaging.

Use `export` for earlier record formats. The workbench downloads the saved
reader for the exact currently selected export.
