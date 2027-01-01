"""Strict program-owned validation of another project's input bundle."""
from pathlib import Path

from .contracts import load_json, require
from .files import freeze_tree, tree_manifest, file_sha256


def freeze_handoff(spec, source_manifest, destination):
    root = Path(spec["path"]).expanduser().resolve(strict=True)
    manifest_path = root / "manifest.json"
    require(file_sha256(manifest_path) == spec["manifest_sha256"], "Handoff manifest byte hash differs from the authorized input.")
    manifest = load_json(manifest_path)
    require(set(manifest) == {"schema", "source", "files"} and manifest["schema"] == "mpv-handoff/1", "Unsupported handoff manifest; expected schema, source and files.")
    require(manifest["source"] == spec["source"], "Handoff sender differs from the authorized task.")
    actual = tree_manifest(root)
    actual.pop("manifest.json", None)
    require(actual == manifest["files"], "Handoff contains missing, changed or unlisted material.")
    require(all(name in actual and actual[name] == row for name, row in source_manifest["files"].items()), "The selected manuscript files differ from the handoff bundle.")
    frozen = freeze_tree(root, destination)
    return {**frozen, "source": spec["source"], "return_to": spec["return_to"], "manifest_sha256": spec["manifest_sha256"]}


def document_bindings(saved):
    """Compare bytes, not only a source filename/locator copied by a worker."""
    found = set()
    def visit(value):
        if isinstance(value, dict):
            if "file" in value and "locator" in value and "excerpt" in value:
                found.add(value["file"])
            if isinstance(value.get("source_file"), str):
                found.add(value["source_file"])
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)
    visit(saved["result"]["data"])
    files = saved["manifest"]["files"]
    return {name: files.get(name) for name in sorted(found)}
