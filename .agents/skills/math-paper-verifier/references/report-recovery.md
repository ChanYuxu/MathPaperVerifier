# Recover a report without redoing checked mathematics

Use this only after all mathematical, citation, historical-comparison and
revision checks have committed. A report-rendering fault does not require a new
translation or a new proof review of unchanged mathematics. After fixing the
presentation code, invoke the single program entrypoint:

```sh
python run.py recover-report /absolute/failed-run \
  --new-run /absolute/new-delivery-epoch --detach --port 0
```

The program locks the stopped original run, compares its controller with a narrow
presentation-only allowlist and checks its actual component/executable pins.
Any change to mathematics, policy, orchestration, tool dependencies, manuscript,
scope or missing committed prerequisites refuses this recovery. Use a normal
new run with an explicit baseline for those changes. Never rewrite old bindings.

It verifies all published attempt manifests and actual results, freezes independent
copies of the inputs and receipts, and preserves the ledger's original attempts,
session identities, token observations, timings and findings. It records both
controllers and the mathematical epoch in `report-recovery.json`. No old
acceptance is copied: report draft, independent whole-report review, acceptance,
ZIP extraction/build and actual kernel replay execute again through the engine.
The fresh archive rebuild can run while the report is independently inspected.
Delivery joins both receipts and verifies their exact candidate and archive
hashes. A recovery keeps its own elapsed time and original mathematical epoch.
All original mathematical attempts remain labelled by their original receipts;
the reader identifies a report recovery and retains original time/cost figures.

Output and failure handling match `start`: inspect the returned observer URL,
engine log and `status`. Failed hash/code/pin checks stop before the new epoch
is published. Missing/corrupt detached Lean expressions fail explicitly; the
report may not replace them with empty text. Preserve both runs on any failure.
A fast report recovery does not establish a fast whole-paper formalization.
