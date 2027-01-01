# Independent project inspection and reorganization

Use this operation on a checked edition when asked to move modules, compare
versions, or inspect an existing Lean project. It does not run mathematical
authors. A fresh manuscript keeps the seven-step defaults.

Fresh managed scaffolds register both `PaperOrder` and `Support` in Lake.
Keep shared helpers in `Support/` when appropriate. Do not register the
library twice. Check an imported project's own targets before using its modules.

1. Check that both run directories and the old evidence are available. Use
   `./mpv inspect-legacy PATH` for the legacy format. For native runs use
   `./mpv compare-bindings BEFORE AFTER` and
   `./mpv compare-evidence BEFORE AFTER`. Optional `--before` and `--after`
   select `interface_checks`, `proof_checks` or `citation_checks`. Without a
   selection use the latest complete check at the highest available level.
   Compare the item, printed number, TeX label and Lean declaration separately.
   Treat rename and split/merge matches as leads for review. Changed display
   text may have identical compiler expressions.
2. Run `./mpv reorganize RUN --checkpoint proof_checks` to list the statement,
   construction and proof locations and their assigned sections. This reads
   the registry and compiler receipt. No Lake execution is involved.
3. Prepare a JSON object with exactly two keys. Copy `source` verbatim from
   this plan. Set `moves` to a map of original Lean module names to unused
   names in the same library, for example
   `{"PaperOrder.Support.Common":"PaperOrder.Support.Operations"}`.
   Only move complete modules. Keep a shared source or split a mixed module
   with the regular Lean author when the destinations require new imports,
   namespace edits or mathematical changes.
4. Only for a project whose build scripts are trusted, run
   `./mpv reorganize RUN --checkpoint proof_checks --moves moves.json --output NEW_DIR --trust-project-build`.
   This operation executes the selected Lake project. It works in a new
   workspace, leaves import forwarders at old paths and exports a candidate,
   an old/new index, a clean build check and kernel replay evidence.
   Do not retry an obsolete plan. Generate a new one from the current receipt.
   A missing or partial catalogue requires normal verification first.
5. Check `changes.json`, the declaration differences, the affected item list,
   `scan-stdout.jsonl`, `replay.json`, `archive-extraction.json` and
   `lean-candidate.zip`. No approval transfers. If asked to verify the new
   manuscript correspondence, use the external-project mode on a new run.
   Keep original and repaired assessments distinct.

