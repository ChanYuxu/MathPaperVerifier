"""Lossless transport for large intermediate Lean catalogues.

The independent isolated/portable extractor continues to publish the
ordinary complete JSON on stdout. No source-level field is abbreviated.
"""
import gzip
from pathlib import Path

from ..core.contracts import canonical, load_json, require
from ..core.files import file_sha256


NAME = "lean-catalogue.json.gz"
THRESHOLD = 8 * 1024 * 1024
FORMAT = "mpv-lean-catalogue-transport/1"


def pack(value, directory):
    """Return stdout bytes. Use an explicit payload path for a large result."""
    raw = canonical(value)
    if len(raw) < THRESHOLD:
        return raw
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / NAME
    with path.open("xb") as dst, gzip.GzipFile(filename="", mode="wb", fileobj=dst, compresslevel=1, mtime=0) as out:
        out.write(raw)
    return canonical({"schema": FORMAT, "file": NAME, "sha256": file_sha256(path)})


def catalogue_path(directory: Path, *, isolated=False):
    raw = directory / "audit" / "stdout.jsonl"
    payload = raw.with_name(NAME)
    if not payload.exists() and not payload.is_symlink():
        return raw
    require(not isolated and payload.is_file() and not payload.is_symlink(),
            "Unexpected intermediate catalogue in an isolated check or invalid file.")
    require(load_json(raw) == {"schema": FORMAT, "file": NAME, "sha256": file_sha256(payload)},
            "Intermediate catalogue does not match the extractor's stdout receipt.")
    return payload
