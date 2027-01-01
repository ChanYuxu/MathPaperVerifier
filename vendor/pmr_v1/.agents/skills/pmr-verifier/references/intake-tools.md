# Verifier Step 1 intake tools

Use the active repository's record tool. Run the commands below from its
repository root. Choose the designated source, task scope, proof route and
requested delivery from the user's instructions and the actual materials.
Record a comparable prior version for [revision review](revision-review.md)
when one is available.

## Verify a handoff bundle

For a native Prover or Writer export, set `BUNDLE` to the directory containing
its `manifest.json` and verify it with this command.

```sh
python3 scripts/research.py verify-bundle "$BUNDLE"
```

Pass `--expected-manifest-sha256 SHA` when the producer separately supplied that
digest. The tool checks the `pmr-codex/1` file list, sizes and raw-byte SHA-256
hashes and checks the recorded input and subject tree digests. On exit 0,
capture `manifest_sha256` from the JSON result with `ok: true`
for the freeze command. The output also identifies the recorded export and
subject when those fields are available.

On exit 2, read `missing`, `unexpected` and `changed` for file differences,
or `error` for invalid metadata, paths or an unreadable bundle. Record the
specific gap and use a corrected export before relying on the handoff.

Identify the exact candidate and claim IDs in the Prover export's `subject/`.
For Writer, read the delivery record in `subject/`. Follow its
`delivery_packet_artifact` to `evidence/<artifact-id>/`. Use
`delivery_packet_files` or the older `delivered_files` to locate the clean
manuscript there when the list is present. Inspect the named packet when the
list is absent. Record any uncertain selection and confirm the intended files
before freezing them.
Use the [task handoff contract](../../../../docs/VERIFIER-SPEC.md#与其他子项目的任务交接)
to determine the material and work scope.

## Freeze the selected input

For a TeX project, set `INPUT` to the project directory and identify the main
TeX file relative to that directory. Check included source, bibliography, macros,
styles and figures that affect the mathematics. For a PDF or other single-file
input, pass that exact file with the applicable scope and route options. When
both TeX and PDF are provided, check which TeX edition produced the PDF. Use a
build record if present and flag any unresolved version mismatch. Record
missing or ambiguous materials and the obligations that can proceed.

```sh
python3 scripts/research.py new verifier --input "$INPUT" \
  --verification-scope whole-paper --proof-route allow-alternative \
  --entrypoint main.tex
```

Select the scope and route options for the task.

| Option | When to pass it |
| --- | --- |
| `--verification-scope whole-paper` | Formalize a full paper |
| `--verification-scope scoped --target DESCRIPTION` | Check a specified definition, result, proof, chapter or candidate. Fix the chapter or section scope for book work |
| `--proof-route required` | Reproduce the original route, including a scoped audit of a written proof |
| `--proof-route allow-alternative` | Permit an independently reviewed alternative, with preference for a valid written route |
| `--require-source-id ID` | Repeat for each known mandatory source ID |
| `--proof-route-id ID` | Repeat when the complete set of original-route targets is known for a scoped `required` task |
| `--entrypoint PATH` | Bind the designated TeX main file relative to the frozen input |

Where route IDs are still unknown, cover the written proofs in the authorized
scoped inventory. Supporting results need applicable statements, dependencies
and Lean evidence.

For a verified handoff, append
`--handoff-bundle "$BUNDLE" --handoff-manifest-sha256 "$MANIFEST_SHA256"`, using
the digest returned by `verify-bundle`. The tool rechecks the bundle and checks
the copied input against the selected files in the manifest. Use any explicitly
requested `--workspace` outside the input and bundle trees.

On exit 0, use `run`, `input_path`, `input_sha256`, `input_file_count` and
`verification_task`. The run contains the matching `input/` and `work/input/`,
frozen rules and `rules/verification-task.json`. For a handoff, use `handoff`
to locate the recorded producer, selected path and original manifest bytes.
On exit 2, read `error` and resolve the selection, mismatch or missing file.
Resume only from a run returned by a successful intake. Reverify a changed
handoff before retrying.

## Protected custody

A new production Verifier run keeps its original input and rules under the run
directory and holds its intake seal at `runs/.verifier-custody/RUN-ID/intake.json`.
The custodian records a digest of each published ledger before replacing
`run.json`. Rechecks require a matching ledger commitment and verify the
recorded bytes of the frozen trees. The acceptance receipt carries the original
intake, input and rule bindings.

Start the Agent from the custodian's terminal and run standalone work commands
through the same write boundary.

```sh
projects/verifier/start --run "$RUN"
python3 scripts/research.py verifier-worker "$RUN" -- python3 my_check.py
```

Only the selected run's `work/` is writable to these workers. The custodian
publishes the edition, checkpoints, reviews and acceptance using the existing
record commands with the actual producer or reviewer session ID. The Agent
prepares the candidate files under `work/`. An unavailable or misconfigured
sandbox blocks the worker launch. The custodian retains write access needed
for publication. Historical runs keep their recorded policy. Synthetic runs
can opt into custody with `new verifier --synthetic --sealed`.

## Render the exact PDF pages

Use `pdf-pages "$PDF"` to get `page_count` and `pdf_sha256`. Set `PDF` to
the exact PDF, preferably under the new run's frozen `input/` for the page review.
Locate the authorized material in the PDF using the reader's page index or a
text search with `pdftotext -layout "$PDF" -`. In extracted text, form feeds
separate physical pages. For scanned pages, use thumbnails or page images.
Use physical page numbers starting at 1, including covers and front matter.
Repeat `--page` for each page to inspect and choose a new output directory
under the run's working area.

```sh
python3 scripts/research.py pdf-pages "$PDF" --page 3 --page 4 \
  --output "$RUN/work/pdf-pages" --expected-sha256 "$PDF_SHA256"
```

Use the raw PDF file hash from the metadata query or the run's input file
record for `PDF_SHA256`. The JSON on exit 0 gives
`page_count`, `pdf_sha256` and a `pages` array with each page number, PNG path,
hash and size. Open those page images to inspect formulas, diagrams and
cross-page clauses. Rendering defaults to 150 DPI. Use `--dpi` for finer print
when needed. The image directory is published after all pages render.

On exit 2, use `error` to correct the file, physical page numbers or output
directory. On a hash mismatch, recover the frozen PDF or confirm a new
intake for a changed edition. If Poppler is missing, check `pdfinfo` and
`pdftoppm` with `python3 scripts/research.py doctor`. Record any pages that
remain unreadable and the affected items before moving on.

## Resume or update an intake

Use the named run's frozen input, `rules/verification-task.json`, current
checkpoint and saved budget. Save new evidence for the same task with
`checkpoint`. A change to the authorized source, scope or required route
uses a new intake linked to the earlier evidence.
