# Verifier Step 2 inventory tools

Start from the exact run and task frozen in Step 1. Run these commands from the
active repository root. The coordinating Agent reads the source, chooses the
mathematical items and assigns the roles of dependencies. A fresh reviewer
checks source coverage and the mathematical role of each operative edge.

## Generate exact source spans

Use `source-span` after locating a statement, proof, convention, definition,
or citation in the frozen source. Pass a path relative to `input/` as
`--file`. For a frozen supplement or external source, add
`--artifact CHECKPOINT-ID` and pass a path relative to that checkpoint.

```sh
python3 scripts/research.py source-span "$RUN" --file sections/main.tex --lines 31 38
python3 scripts/research.py source-span "$RUN" --file sections/main.tex --match "$EXACT_TEXT"
python3 scripts/research.py source-span "$RUN" --artifact "$REFERENCE" \
  --file reference.pdf --page 2 --box 45 180 420 110
```

Choose one text selector for TeX or other UTF-8 text.

| Selector | Meaning |
| --- | --- |
| `--lines FIRST LAST` | One-based inclusive lines, including their original line endings |
| `--bytes START END` | Zero-based byte offsets with an exclusive end |
| `--match TEXT` | Exact text occurring once in the selected source |
| `--page PAGE --box X Y WIDTH HEIGHT` | One-based physical PDF page and integer crop in points from the upper left, in the page's displayed orientation |

For PDF use the whole extracted crop or narrow it with `--bytes` or
`--match`. Use the Step 1 rendered pages to check formulas, figures,
and cross-page content. Make a separate span for each part.

On exit 0, copy the `span` object unchanged into the source registry. Its
`file_sha256` identifies the frozen file, and `sha256` identifies the exact
selected bytes. The response also gives `text`, `source_path`, and the run's
`input_sha256`. Use the primary statement span's hashes for the node's
`source_sha256` and `source_excerpt_sha256`. For an artifact span, record
its checkpoint as the node's `source_artifact`.

On exit 2, read `error`. Use explicit bounds when exact text is repeated,
correct invalid ranges or pages, and select the actual file in the frozen
manifest when a path is missing. For a missing PDF tool, check `pdfinfo` and
`pdftotext` with `doctor`. When a PDF crop has no extractable text, save the
rendered page as visual evidence and record the outstanding text binding.

## Freeze and check the source graph

Read the authorized source and its operative context. Include definitions,
statements, constructions, examples, prose claims and substantive proof
steps in scope. Mark the main conclusions with `is_main`.

Write a single JSON file for the graph with `input_sha256`, `inventory`,
`coverage.complete`, `nodes`, and `source_registry`. Use the
[source registry fields](source-registry.md#registry-sections) for statements,
body-text definitions, citations and proof steps. Use a stable ID for each
mathematical item and retain the original label and printed locator. A
definition explicitly records whether it is numbered. Store each body-text
definition's `number` as a positive JSON integer, for example `1` for
「正文定义 01」. Append new numbers after the existing assignments. For TeX,
include the actual label in a statement span when registering `source_label`.
Check printed numbering against the designated PDF.

Give each mathematical node `statement_dependencies`, `proof_dependencies`
and their union `dependencies`. Optional `context_dependencies` refer to
other recorded nodes. Use a background node for a contextual graph link or
the citation registry for a bibliographic reference. Register supporting
node IDs used to discharge citation premises among the proof prerequisites.
Keep detached proofs and inherited conditions at their separate locations.

```sh
python3 scripts/research.py checkpoint "$RUN" --file "$GRAPH_JSON"
python3 scripts/research.py verify-graph "$RUN" --subject "$GRAPH" --summary
```

`GRAPH` is the `id` in the checkpoint JSON. Pass the actual
native session ID using `--session` if `CODEX_THREAD_ID` is unavailable.
Read `binding` to confirm the run, input and subject hashes. On exit 0,
`status: checked` means the submitted graph passed structural checks and
declares coverage complete for the frozen scope. `status: partial` means
the structure passed with coverage still declared incomplete. Both return
`acceptance: false`. Preserve unresolved sources or prerequisites and the
scope available for independent review.

On exit 2, read `diagnostics` or `error`. Fix the working JSON and save a
new checkpoint. Use `verify-graph --node NODE` to read just a node's exact
spans, proof steps, references, and cited results. Repeat `--node` to read
several nodes with one validation. Without a view flag,
`verify-graph` returns the full diagnostic evidence. For TeX references
awaiting disposition, reuse the occurrence keys and follow the
[reference disposition rules](source-registry.md#registry-sections). A cycle
diagnostic includes a loop of IDs. Check which edge is operative or whether a
node combines different facts. Keep a necessary premise in the graph.

## Compare graph checkpoints

When a node, span or edge changes, compare the new frozen graph to the last
relevant reviewed graph. A changed source edition uses its own Step 1 run.
Keep the IDs and original labels of established items. Add newly discovered
concepts with their introducing passages, scope and use sites.

```sh
python3 scripts/research.py graph-impact "$RUN" --subject "$GRAPH" \
  --baseline "$OLDER_GRAPH"
```

Add `--baseline-run "$OLDER_RUN"` for a checkpoint in another run. Both
graphs must pass the structural checks above. The comparison reads the
frozen source registry and typed edges. It can run before Lean files exist.

- `triggers` lists added, removed or modified items by dimension and lists
  added or removed prerequisites when an edge changes.
- `review_queues.statement` and `review_queues.proof` list the affected
  IDs. `affected` provides a shortest path from each affected item back
  to a trigger in each edition where such a path exists.
- `unbound_input_changes` lists changed files or parts outside the compared
  text spans, such as a changed macro file or revised PDF. Review these for
  possible missing mathematical changes and add explicit bindings if needed.
- `definition_number_conflicts` lists reused or changed supplementary numbers.
  Repair the numbering against the earlier record. `definition_use_changes`
  lists changed use-site excerpts so the reviewer can inspect their roles.

On exit 2, use the baseline/current diagnostic prefixes to resolve the
invalid snapshot before deriving an impact list. Use the separate
[revision review](revision-review.md) comparison when checking actual
Lean declarations and proof changes.

## Independent section census

For a protected whole-paper run, the independent reviewer starts by reading
the frozen source packet, before opening the coordinator's graph.

```sh
python3 scripts/research.py section-inventory "$RUN"
python3 scripts/research.py section-inventory-save "$RUN" \
  --file "$RUN/work/section-observations.json" --session "$REVIEWER"
```

The packet gives the file hashes, TeX section ranges and scanned theorem
environments. A PDF-only input uses physical pages. The reviewer reads the
source in each range, including prose definitions and implied dependencies.
In the observations JSON, set `inventory_sha256` to the packet's `sha256`.
Give every section a `reason`, its own keyed `items` with `kind` and
`source`, and keyed `candidates` with an `item` match or an `excluded`
reason. Use independent IDs and spans returned by `source-span`. Record each
operative statement or proof dependency in `edges` with `node`, `role`,
`requires`, `source` and `reason`.

After freezing those observations, compare them with the graph. Add
`section_inventory` to the graph review JSON with `observations` set to that
artifact ID and `matches` mapping independent IDs to graph IDs. Include the
artifact in `evidence_hashes` and pass it to `review --evidence-artifact`.
The program checks that all sections and scanned candidates were addressed,
that matched items agree in kind and source location, and that the two sets
of typed edges agree. Resolve mismatches before passing the graph review.

## Review the exact graph

Use the source-only packet for Step 2. It verifies the graph, binds the
referenced source artifacts, and returns counts, diagnostics and exact paths.
Pass extra material with `--evidence-artifact ID`. Open the named file or node
only when needed for the review.

```sh
python3 scripts/research.py review-packet "$RUN" --inventory --subject "$GRAPH"
python3 scripts/research.py review-packet "$RUN" --inventory --subject "$GRAPH" \
  --baseline "$OLDER_GRAPH" --baseline-review "$OLDER_REVIEW"
```

For the first review, check the full source for coverage, including operative
prose and implied premises. Identify omissions, wrong locators, misclassified
edges, and open dependencies by stable ID and source location. Check the
packet's unlocated external results and repeated citation assignments. The
repeat list identifies candidates for review, including valid multiple uses.

For a revision in the same run, start with `revision.inspect_node_ids`.
The packet includes changed records, affected statement and proof queues,
added and removed items, and the prior review's scoped findings. Verify
coverage and any unscoped findings separately. Cite the earlier independent
review when using a judgment with unchanged evidence. An unchanged record
only establishes the bounds of the comparison. Give a current independent
judgment of whether the earlier review covers the relevant question.
Read `graph-impact` for paths of a disputed impact.

Track one current graph review per revision chain. Apply the known findings
together before requesting the next independent review. Wait for its exact
review record before dispatching another revision in that chain. Work such as
provisional Lean interface preparation can proceed in parallel. Use the
reviewed graph and stable Lean project/mapping when binding Step 3 evidence.

Save the actual independent output as a review JSON with `subject_sha256`,
`evidence_hashes`, `verdict`, `summary`, `checked_items` and `issues`.
Register it with `review RUN --subject GRAPH --file REVIEW --session REVIEWER`
and an `--evidence-artifact` argument for every ID in the packet's
`evidence_hashes`. Save the returned review ID.
On a stale binding error, prepare a new packet for the current graph.
Repair and refreeze on blocking findings.
Use the reviewed graph for Step 3 and keep earlier checkpoints. Save the
whole-source inventory and graph review references required by the
[final report](report-format.md#whole-project-evidence).
