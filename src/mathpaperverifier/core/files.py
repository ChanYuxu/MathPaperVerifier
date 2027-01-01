"""Content-bound immutable inputs and artifacts, separate from worker directories."""
from pathlib import Path
import hashlib
import os
import shutil
import errno
import sys
from functools import lru_cache

from .contracts import digest, load_json, require, write_json

IGNORED = {".git", ".lake", ".venv", "__pycache__", "node_modules", ".runtime", ".DS_Store", ".env", "auth.json"}


def snapshot_copy(source, destination):
    """Independent file bytes; APFS shares blocks until either copy changes.

    Never use hard links between editable branches and frozen evidence. Other
    filesystems retain the ordinary copy path and the caller's hash checks.
    """
    if sys.platform == "darwin" and not Path(destination).exists():
        import ctypes
        clone = getattr(ctypes.CDLL(None, use_errno=True), "clonefile", None)
        if clone is not None:
            clone.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
            clone.restype = ctypes.c_int
            if clone(os.fsencode(source), os.fsencode(destination), 0) == 0:
                return str(destination)
            code = ctypes.get_errno()
            if code not in {errno.EXDEV, errno.ENOTSUP, errno.ENOSYS, errno.EINVAL, errno.EPERM}:
                raise OSError(code, os.strerror(code), str(destination))
    return shutil.copyfile(source, destination)


@lru_cache(maxsize=16384)
def _file_digest(filename, device, inode, size, modified, changed):
    path = Path(filename)
    with path.open("rb") as stream:
        value = hashlib.file_digest(stream, "sha256").hexdigest()
    after = path.stat()
    require((after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
            == (device, inode, size, modified, changed), "A component executable changed while fingerprinting.")
    return value


def file_binding(path):
    path = Path(path).resolve(strict=True)
    stat = path.stat()
    return {"path": str(path), "sha256": _file_digest(str(path), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)}


def inside(root: Path, relative: str, *, exists=True) -> Path:
    require(isinstance(relative, str) and relative and not Path(relative).is_absolute(), "Use a relative artifact path.")
    require(".." not in Path(relative).parts, "Artifact paths cannot traverse parents.")
    value = (root / relative).resolve(strict=exists)
    require(value.is_relative_to(root.resolve()), "Artifact escapes its root.")
    return value


def file_sha256(path):
    return file_binding(path)["sha256"]


def read_json_at(root, relative):
    """Confine a candidate path to the work directory before decoding it."""
    return load_json(inside(root, relative))


def receipt_json(record, name, error):
    """Read a published file only after matching the receipt's per-file digest."""
    path = inside(Path(record["artifact"]), name)
    require(file_sha256(path) == record["manifest"]["files"][name]["sha256"], error + name)
    return load_json(path)


def tree_manifest(root: Path) -> dict:
    result = {}
    for directory, subdirs, names in os.walk(root, followlinks=False):
        current = Path(directory)
        subdirs[:] = sorted(name for name in subdirs if name not in IGNORED)
        for name in subdirs + names:
            path = current / name
            require(not path.is_symlink(), f"Source symlinks require an explicit dependency adapter: {path}")
        for name in sorted(names):
            if name in IGNORED:
                continue
            path = current / name
            require(path.is_file(), f"Unsupported source file: {path}")
            result[path.relative_to(root).as_posix()] = {"sha256": file_binding(path)["sha256"], "bytes": path.stat().st_size}
    return result


def freeze_tree(source: Path, destination: Path) -> dict:
    require(source.is_dir() and not destination.exists(), "Freeze a real directory into a new destination.")
    before = tree_manifest(source)
    require(before, "Cannot freeze an empty source.")
    destination.mkdir(parents=True)
    for relative in before:
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        snapshot_copy(source / relative, target)
    require(tree_manifest(source) == before == tree_manifest(destination), "Source changed during freezing.")
    return {"files": before, "sha256": digest(before)}


def freeze_files(source: Path, destination: Path, paths: list[str]) -> dict:
    require(not destination.exists(), "A frozen artifact already exists.")
    require(len(paths) == len(set(paths)) and paths, "List distinct input files.")
    destination.mkdir(parents=True)
    for relative in sorted(paths):
        path = inside(source, relative)
        require(path.is_file() and not (source / relative).is_symlink(), "Freeze regular input files.")
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        snapshot_copy(path, target)
    manifest = tree_manifest(destination)
    require(len(manifest) == len(paths), "Explicit input files must not be inside excluded runtime/cache directories.")
    for relative, row in manifest.items():
        require(hashlib.sha256(inside(source, relative).read_bytes()).hexdigest() == row["sha256"],
                "Input changed during freezing.")
    return {"files": manifest, "sha256": digest(manifest)}


def verify_tree(root: Path, manifest: dict) -> None:
    actual, expected = tree_manifest(root), manifest["files"]
    if actual != expected:
        changed = sorted(k for k in actual.keys() | expected.keys() if actual.get(k) != expected.get(k))
        require(False, f"Frozen file manifest changed: {root} ({len(changed)} paths, first: {changed[:3]!r})")
    require(digest(expected) == manifest["sha256"], f"Frozen file manifest changed: {root} (digest)")


def publish(work: Path, destination: Path, result: dict) -> dict:
    """Copy candidate bytes, then bind the receipt to the copied bytes."""
    manifest = freeze_tree(work, destination)
    write_json(destination.parent / (destination.name + ".receipt.json"), {"result": result, "manifest": manifest})
    return manifest
