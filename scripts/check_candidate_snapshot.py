"""Audit a trusted local candidate ZIP without writing to the run or inferring acceptance."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from zipfile import ZipFile
import json

from mathpaperverifier import __version__
from mathpaperverifier.components.lean import link_packages, run_audit
from mathpaperverifier.core.contracts import Context, digest, load_json, require, write_json
from mathpaperverifier.core.files import file_binding, inside, tree_manifest, verify_tree
from mathpaperverifier.core.store import Store


def unpack(root, data, project):
    archive = root / "candidate.zip"
    require(file_binding(archive)["sha256"] == data.get("zip_sha256"), "Different candidate archive.")
    reference = inside(root, "project")
    manifest = tree_manifest(reference)
    require(digest(manifest) == data["manifest"], "Frozen candidate changed.")
    with ZipFile(archive) as z:
        info = json.loads(z.read("candidate.json"))
        require(info["kind"] == "working-copy" and info["independent_review"] is False
                and info["manifest"] == data["manifest"], "Wrong candidate scope.")
        selected = {n for n in manifest if n.endswith(".lean") or n in {
            "lakefile.toml", "lean-toolchain", "lake-manifest.json", "task.json"}}
        require(sorted(manifest.keys()-selected) == info["omitted_files"], "Incorrect omission list.")
        extra = {n for n in ("declarations.json","working-graph.json","candidate-map.json") if (root/n).is_file()}
        require(sorted(z.namelist()) == sorted({"project/"+s for s in selected} | extra | {"candidate.json"}),
                "Missing, duplicate or foreign ZIP member.")
        for name in extra:
            require(z.read(name) == inside(root, name).read_bytes(), "Changed candidate metadata.")
        project.mkdir()
        for name in sorted(selected):
            raw = z.read("project/" + name)
            require(raw == inside(reference, name).read_bytes(), "Changed candidate source.")
            path = inside(project, name, exists=False)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
    require(tree_manifest(project) == {k:manifest[k] for k in selected}, "Unpacked project changed.")
    return info["omitted_files"]


def audit(run, output):
    began = monotonic()
    request = load_json(run/"request.json")
    require(load_json(run/"bindings.json")["request_sha256"] == digest(request), "Changed request.")
    record = Store(run).completed(only={"candidate_snapshot"}).get("candidate_snapshot")
    require(record, "No committed candidate.")
    root = Path(record["artifact"])
    data = record["result"]["data"]
    verify_tree(root,record["manifest"])
    require(load_json(root/"component-result.json") == record["result"] and data.get("modules")
            and not data.get("external"), "Need a native compiled candidate with a module inventory.")
    require(not output.is_relative_to(run), "Diagnostics belong outside the run.")
    output.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory(dir=output) as scratch:
        folder = Path(scratch)
        project = folder/"project"
        omitted = unpack(root, data, project)
        link_packages(project, request)
        frozen = tree_manifest(project)
        config = {**request, "workers":1, "isolated_history":True, "incremental_checks":False}
        ctx = Context(folder, folder, "archive-diagnostic", config, {}, lambda:False, lambda *_:None)
        checks = folder/"checks"
        catalogue, rows, replay = run_audit(ctx,project,sorted(data["modules"]),[],checks,replay=True,reuse=False)
        require(catalogue["modules"] == data["modules"] and frozen == tree_manifest(project),
                "Isolated project or its module coverage changed.")
        index = load_json(inside(root, "declarations.json"))
        require(digest(index) == data["index_sha256"] and set(rows)==set(index)
                and all({k:rows[name].get(k) for k in expected} == expected for name,expected in index.items()),
                "Declaration index changed after ZIP extraction.")
        require(not replay["skipped"], "Unsafe or partial declaration skipped by replay.")
        require(file_binding(root/"candidate.zip")["sha256"] == data["zip_sha256"], "Candidate ZIP changed.")
        for name in ("scan/stdout.jsonl","replay/stdout.jsonl","replay.json"):
            path = output / name.replace("/", "-")
            path.write_bytes((checks / name).read_bytes())
        info = {"schema":"mpv-candidate-check/1","version":__version__, "request":digest(request),
                "candidate_attempt":record["attempt"], "archive_sha256": data["zip_sha256"],
                "omitted":omitted,"source_sha256":digest(frozen),"modules":catalogue["modules"],
                "index_sha256":digest(index),"kinds":dict(Counter(x["kind"] for x in rows.values())),
                "declarations":len(rows),"replayed":len(replay["declarations"]),
                "axioms":sorted({a for x in rows.values() for a in x["axioms"]}),
                "skipped":replay["skipped"], "scan_findings":load_json(checks/"scan/stdout.jsonl")["findings"],
                "local_dependencies":True, "portable_build_verified": False, "acceptance":False,
                "scope":"Candidate compiler comparison only. No semantic, proof-route or local-goal judgment.",
                "seconds":round(monotonic()-began,3)}
    info["evidence"] = tree_manifest(output)
    write_json(output/"diagnostic.json",info)
    return info


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("run",type=Path)
    cli.add_argument("output",type=Path)
    args = cli.parse_args()
    print(json.dumps(audit(args.run.resolve(strict=True), args.output.resolve()), indent=2))

