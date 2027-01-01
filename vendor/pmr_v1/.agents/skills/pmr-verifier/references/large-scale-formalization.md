# Dependency and build scaling

Use this guide when scheduling, Lean builds, audits, or evidence storage
begin to dominate a large formalization. Measure source nodes and edges, Lean
modules and declarations, and evidence size alongside lines of Lean. A
ten-million-line source tree is a design target. Capacity claims need actual
measurements on a representative project and toolchain.

## Use the current tools efficiently

- Keep the [paper-order Lean modules and shared foundations](source-archive-and-workbench.md#lean-project-organization-and-storage)
  small enough for local edits and checks. Maintain narrow imports for
  source-facing declarations. Share the pinned dependency environment.
- Assign a coherent group of ready nodes to each worker. Run focused checks
  on its modules first. Share one frozen project snapshot and Lean catalogue
  across receipts that genuinely use those inputs. Assign build and audit
  slots according to measured CPU, peak memory and disk I/O. Count the
  parallelism inside each Lean build when choosing how many builds to run.
- Compare graph revisions with [`graph-impact`](inventory-tools.md#compare-graph-checkpoints)
  and implementation revisions with [`change-impact`](revision-review.md#select-the-baseline).
  Use [`interface-rebind-ready`](interface-tools.md#carry-forward-an-unchanged-reviewed-interface)
  where the exact source scope and actual Lean interface still match. Handle
  changed scopes, interfaces and proofs through their existing review gates.
- Aggregate branch evidence at integration. Follow the [final check plan](check-tools.md#freeze-the-check-plan)
  for the integrated frozen scope, including the clean build and applicable
  kernel replay. Keep source correspondence, proof checks and human review
  attached to the same accepted subject.

The current workflow loads and validates the run archive, recomputes
readiness over the graph, and serializes receipt writes through the run lock
and atomic `run.json` replacement. Track these costs before choosing what to
optimize. The changes below describe a backend design for larger workloads.

## Version the graph and index both directions

1. Keep stable mathematical node IDs independent of filenames and printed
   numbers. Organize node records by source section, with an `additional`
   subtree for definitions in prose. Store source anchors, the mapping to
   Lean declarations and modules, and typed edges in versioned shards
   referenced by a frozen manifest. Validate cross-shard references and the
   acyclicity of the combined scheduling graph before selecting a revision.
2. Maintain forward prerequisite and reverse dependent indexes for each
   graph revision. Keep statement and proof vertices distinct and retain
   contextual edges for reading and provenance. Link the source dependency
   graph to the actual Lean module imports and declaration dependencies so
   changes can be traced through the appropriate edges. Query a node or a
   bounded subgraph for each Agent packet and report view.
3. Derive the ready queue from current evidence. Track unmet prerequisites
   per task and version. When a receipt becomes usable or is superseded,
   update its direct dependents and propagate changes in usability. For graph
   edits, start from changed nodes, edges and source obligations and walk the
   affected dependents using both the old and new graphs. Apply statement,
   definition-body and proof changes to their respective evidence paths.
   Reuse an independent review only when the current acceptance rules allow it.
4. Publish graph revisions, indexes and queue state consistently. Preserve
   the exact graph version, prerequisite receipt IDs and lease owner when
   accepting a commit. Make event processing retryable without counting a
   receipt twice. Verify evidence against the frozen manifest, keep derived
   indexes rebuildable and retain complete integrity checks for publication
   and reproduction.

## Build and audit by affected module

- Bound local rebuilds by the changed modules and reverse import closure.
  Schedule independent ready modules or packages concurrently. Isolate
  writable build outputs per worktree and share compatible read-only
  dependencies. Check interface and proof evidence separately where the Lean
  rebuild and the source dependency graph have different affected sets.
- Key reusable build outputs by the exact module inputs, imported environment,
  toolchain, dependency pins and relevant build options. Bind an audit to its
  actual input environment, extractor version and requested checks. Carry
  forward semantic review only through the corresponding receipt checks.
- Store reusable immutable source and evidence objects once by content hash
  and reference them through per-revision manifests. Preserve reconstructible
  paths and hashes for a full project export. Keep generated build products
  in caches with separately measured storage budgets.

## Verify the scaling changes

Compare incremental readiness and affected sets with a full recomputation.
Exercise a leaf edit, a shared-foundation change, edge additions and removals,
an expired claim and concurrent submissions. Test that stale evidence is
rejected and that an interrupted commit can be resumed consistently.

Measure cold and warm queue latency, build and audit time, peak memory, bytes
read and written, cache reuse, and archive growth for those cases. Record the
number of nodes, edges, modules, declarations and workers behind each result.
Report capacity only for the sizes and concurrency settings actually tested.
