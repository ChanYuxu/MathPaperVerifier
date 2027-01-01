"""An isolated historical baseline cannot import the manuscript's project."""
from dataclasses import replace
import re

from ..core.contracts import ComponentInfo, Result, digest, require, write_json
from ..core.evidence_dates import validate_evidence_date
from ..core.files import file_binding, inside, tree_manifest
from ..core.policy import data, payload_path, source_span, unique, validate_comparison_links
from .lean import prepare_project, run_audit, proved, dependency_path
from ..runtime.process import run_independent


class HistoricalChecks:
    info = ComponentInfo("history.isolated", "4", ("history.isolated",))

    def execute(self, task, context):
        candidate = data(context.inputs, "literature")
        validate_comparison_links(candidate)
        comparisons = unique(candidate["comparisons"])
        identifiers = list(comparisons)

        def operation(cid):
            def verify(cancelled):
                root = context.work / "comparisons" / digest(cid)
                root.mkdir(parents=True)
                isolated = replace(context, work=root, cancelled=cancelled,
                                   config={**context.config, "packages_dir": None, "isolated_history": True})
                receipt = check_comparison(isolated, candidate, comparisons[cid])
                return {**receipt, "execution_roots": {
                    step: (root / f"{cid}-{step}-checks").relative_to(context.work).as_posix()
                    for step in ("baseline", "comparison")}}
            return verify

        results = run_independent([operation(cid) for cid in identifiers], context.cancelled,
                                  max_workers=context.config.get("process_workers", 1)) if identifiers else []
        receipts = dict(zip(identifiers, results, strict=True))
        for claim in candidate["claims"]:
            if claim["decision"] in {"reduction", "strict_extension"}:
                require(claim["comparison"] in receipts, "Mathematical comparison needs an isolated receipt.")
                if claim["decision"] == "strict_extension":
                    require(comparisons[claim["comparison"]]["separation"], "A strict extension needs a checked separation witness.")
        return Result({"ok": True, "comparisons": receipts, "searches": candidate["searches"], "claims": candidate["claims"]})


def comparison_kit(row, source):
    """The author preflight and isolated build check the same module boundaries."""
    baseline_modules = row["prior_modules"] + row["background_modules"]
    require(row["prior_modules"] and row["comparison_modules"] and len(set(baseline_modules + row["comparison_modules"])) == len(baseline_modules + row["comparison_modules"]),
            "Historical and comparison modules must be disjoint.")
    files = tree_manifest(source)
    require("lean-toolchain" in files and all(name == "lean-toolchain" or re.fullmatch(r"History(?:/[A-Za-z_][A-Za-z0-9_']*)*\.lean", name) for name in files),
            "Historical kits allow only pinned History Lean source; Lake config, packages and compiled files are forbidden.")
    modules = {name.removesuffix(".lean").replace("/", ".") for name in files if name.endswith(".lean")}
    require(modules == set(baseline_modules + row["comparison_modules"]), "Every historical source module must have an explicit baseline/background/comparison role.")
    cid = row["id"]
    require("/" not in cid and ".." not in cid, "Use a simple comparison identifier.")
    return baseline_modules, files


def check_comparison(context, candidate, row):
    cid = row["id"]
    validate_evidence_date(row["publication_date"], publication=True)
    provenance = {}
    require(row["target_claim"] in unique(data(context.inputs, "inventory")["contributions"]), "Historical comparison has an unknown manuscript contribution.")
    source_span(row["target_source"], payload_path(context.inputs, "intake", data(context.inputs, "intake")["view"]))
    for key in ("prior_source", "proof_source", "publication_source"):
        path = payload_path(context.inputs, "literature", row[key]["file"])
        provenance[key] = {**row[key], **file_binding(path)}
    source = payload_path(context.inputs, "literature", row["project"])
    baseline_modules, files = comparison_kit(row, source)
    baseline_source = context.work / (cid + "-source")
    baseline_source.mkdir()
    (baseline_source / "lean-toolchain").write_bytes((source / "lean-toolchain").read_bytes())
    (baseline_source / "lakefile.toml").write_text('name = "mpv_history"\n[[lean_lib]]\nname = "History"\n')
    write_json(baseline_source / "lake-manifest.json", {"version": "1.1.0", "packagesDir": ".lake/packages", "packages": [], "name": "mpv_history", "lakeDir": ".lake"})
    for module in baseline_modules:
        relative = module.replace(".", "/") + ".lean"
        original = inside(source, relative)
        target = baseline_source / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(original.read_bytes())
    baseline = context.work / (cid + "-baseline")
    prepare_project(baseline_source, baseline, context.config)
    _, baseline_rows, baseline_replay = run_audit(context, baseline, baseline_modules, [],
                                                 context.work / (cid + "-baseline-checks"), replay=True, reuse=False)
    prior = row["prior_declaration"]
    require(prior in baseline_rows and proved(baseline_rows[prior])
            and baseline_rows[prior]["module"] in row["prior_modules"], "Historical theorem has no isolated proof in the designated prior modules.")
    combined = context.work / (cid + "-comparison")
    prepare_project(baseline_source, combined, context.config)
    for module in row["comparison_modules"]:
        relative = module.replace(".", "/") + ".lean"
        target = combined / relative; target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((source / relative).read_bytes())
    checks = [row["bridge"]] + ([row["separation"]] if row["separation"] else [])
    if row["separation"]:
        checks += [{"id": "distinct:bridge", "goal": row["bridge"]["goal"], "proof": row["separation"]["proof"], "outcome": "distinct"},
                   {"id": "distinct:separation", "goal": row["separation"]["goal"], "proof": row["bridge"]["proof"], "outcome": "distinct"}]
    _, all_rows, replay = run_audit(context, combined, baseline_modules + row["comparison_modules"], checks,
                                     context.work / (cid + "-comparison-checks"), replay=True, reuse=False)
    historical = {name for name, info in baseline_rows.items() if info["module"] in baseline_modules and proved(info)}
    allowed = {prior, *row["allowed_background"]}
    require(allowed <= historical, "Approved historical background is not in the isolated baseline.")
    for check in checks:
        require(dependency_path(all_rows, check["proof"], historical - allowed) is None,
                "Comparison uses unapproved historical proof declarations.")
    # Reject a prior theorem mentioned only in a type or annotation. For
    # forbidden declarations the conservative all-reference check above stays.
    path = dependency_path(all_rows, row["bridge"]["proof"], {prior}, mode="body")
    reductions = [claim for claim in candidate["claims"] if claim["comparison"] == cid and claim["decision"] == "reduction"]
    require(not reductions or (path and len(path) >= 2 and all_rows[path[0]]["module"] in row["comparison_modules"]),
            "The reduction does not use its named historical theorem in the bridge proof body.")
    return {"target_claim": row["target_claim"], "comparison_sha256": digest(row), "path_mode": "body",
            "historical_dependency_path": path, "baseline_replay": baseline_replay, "comparison_replay": replay,
            "sources": provenance, "publication_date": row["publication_date"], "source_kit_sha256": digest(files),
            "controlled_configuration": True, "external_packages": [], "background_modules": row["background_modules"]}
