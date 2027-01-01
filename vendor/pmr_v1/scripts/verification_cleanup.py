"""Clean Verifier working receipts and reclaim duplicate process output."""

import argparse
import ctypes
import errno
import hashlib
import json
import os
import re
import shutil
import stat
import struct
import sys
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


PROCESS_FILES = {"stdout.txt", "extraction.stdout.txt", "extraction.stdout.txt.gz", "catalogue.json"}
MIN_CLONE_BYTES = 64 * 1024
CLONE_ATTRIBUTES = 0x8 | 0x100 | 0x1000  # Private size, data-stream ID, full clone count.
EXPORT_STAGE = re.compile(r"\.(?:pending|process-cleanup)-[a-z0-9_]{8}")
AUDIT_DIRECTORY = re.compile(r"\d{8}T\d{6}Z-[a-f0-9]{10}")


def add_cleanup_option(parser):
    parser.add_argument("--cleanup", action=argparse.BooleanOptionalAction, default=None,
                        help="Clean redundant process records after final Verifier delivery (enabled unless opted out).")


def after_delivery(run, state, delivery, override):
    if not delivery or delivery["status"] not in {"accepted", "completed_with_findings"}:
        return None
    enabled = state.get("cleanup_process_records", True) if override is None else override
    if not enabled:
        return {"enabled": False}
    try:
        return {"enabled": True, **cleanup_process_records(run, state)}
    except (OSError, ValueError, KeyError, TypeError) as error:
        return {"enabled": True, "warnings": [str(error)]}


class AttrList(ctypes.Structure):
    _fields_ = [("bitmap_count", ctypes.c_uint16), ("reserved", ctypes.c_uint16),
                ("common", ctypes.c_uint32), ("volume", ctypes.c_uint32),
                ("directory", ctypes.c_uint32), ("file", ctypes.c_uint32),
                ("extended", ctypes.c_uint32)]


class MacFileClones:
    def __init__(self):
        libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        self.getattrlist = libc.getattrlist
        self.getattrlist.argtypes = [ctypes.c_char_p, ctypes.POINTER(AttrList), ctypes.c_void_p,
                                    ctypes.c_size_t, ctypes.c_ulong]
        self.clone = libc.fclonefileat
        self.clone.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
        self.copy_metadata = libc.copyfile
        self.copy_metadata.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_uint32]
        self.attributes = AttrList(5, 0, 0x80000000, 0, 0, 0, CLONE_ATTRIBUTES)

    def info(self, path):
        buffer = ctypes.create_string_buffer(44)
        # FSOPT_ATTR_CMN_EXTENDED | FSOPT_NOFOLLOW.
        if self.getattrlist(os.fsencode(path), ctypes.byref(self.attributes), buffer, len(buffer), 0x21):
            return None
        if struct.unpack_from("=I5I", buffer) != (44, 0x80000000, 0, 0, 0, CLONE_ATTRIBUTES):
            return None
        private, identity, count = struct.unpack_from("=qQI", buffer, 24)
        return (private, identity, count) if identity and count else None

    def replace(self, source, source_stamp, target, target_stamp, expected_identity, temporary):
        with checked_file(source, source_stamp) as stream:
            directory = os.open(temporary.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                if self.clone(stream.fileno(), directory, os.fsencode(temporary.name), 0):
                    error = ctypes.get_errno()
                    raise OSError(error, os.strerror(error), temporary)
            finally:
                os.close(directory)
            try:
                # COPYFILE_METADATA | COPYFILE_NOFOLLOW. The data fork stays cloned.
                if stamp(target.lstat()) != target_stamp:
                    raise ValueError(f"Process file changed during cleanup: {target}")
                if self.copy_metadata(os.fsencode(target), os.fsencode(temporary), None, 7 | (3 << 18)):
                    error = ctypes.get_errno()
                    raise OSError(error, os.strerror(error), target)
                clone = self.info(temporary)
                if (not clone or clone[1] != expected_identity or temporary.stat().st_size != target_stamp[2]
                        or stamp(os.fstat(stream.fileno())) != source_stamp
                        or stamp(target.lstat()) != target_stamp):
                    raise ValueError(f"Process file changed during cleanup: {target}")
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)


def stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def checked_file(path, expected):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
        if stamp(os.fstat(stream.fileno())) != expected:
            raise ValueError(f"Process file changed during cleanup: {path}")
        yield stream


def digest(path, expected):
    with checked_file(path, expected) as stream:
        value = hashlib.file_digest(stream, "sha256").hexdigest()
        if stamp(os.fstat(stream.fileno())) != expected:
            raise ValueError(f"Process file changed during hashing: {path}")
    return value


def process_path(root, name):
    if any(part in {"", ".", ".."} for part in name.split("/")):
        raise ValueError(f"Invalid process record path: {name}")
    path = root / name
    if path.resolve(strict=True) != path:
        raise ValueError(f"Process record path crosses a symlink: {path}")
    return path


def indexed_process_files(run, state):
    for family in ("commands", "artifacts"):
        for row in state[family].values():
            for name, entry in row["files"].items():
                if Path(name).name in PROCESS_FILES and entry["bytes"] >= MIN_CLONE_BYTES:
                    yield process_path(run, row["path"] + "/" + name), entry
    for row in state["exports"]:
        path = process_path(run, row["path"] + "/manifest.json")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != row["manifest_sha256"]:
            raise ValueError(f"Export manifest changed: {path}")
        export = json.loads(raw)
        for name, entry in export["files"].items():
            if Path(name).name in PROCESS_FILES and entry["bytes"] >= MIN_CLONE_BYTES:
                yield process_path(path.parent, name), entry


def receipt_directory(argv, cwd):
    location = None
    for index, arg in enumerate(argv):
        if arg.startswith("--receipt-dir="):
            location = arg.split("=", 1)[1]
        elif arg == "--receipt-dir" and index + 1 < len(argv):
            location = argv[index + 1]
    return Path(os.path.abspath(cwd / location)) if location else None


def audit_catalogues(run, state):
    work = run / "work"
    bound_paths = set()
    audits = []
    for row in state["commands"].values():
        if "receipt.json" not in row["files"]:
            continue
        receipt = json.loads(process_path(run, row["path"] + "/receipt.json").read_bytes())
        if not isinstance(receipt, dict):
            continue
        argv = receipt.get("argv", ())
        cwd = Path(receipt.get("cwd", run))
        bound_paths.update(Path(name) for name in receipt.get("before", {}))
        for argument in argv:
            value = argument.partition("=")[2] if argument.startswith("--") and "=" in argument else argument
            if Path(value).name == "catalogue.json":
                bound_paths.add((cwd / value).resolve())
        if (receipt.get("status") != "finished" or receipt.get("exit_code") != 0
                or not any(Path(arg).name == "lean_environment_audit.py" for arg in argv[:3])
                or "--stdout-only" in argv or "stdout.txt" not in row["files"]):
            continue
        supplied = receipt_directory(argv, cwd)
        if supplied and supplied.is_relative_to(work) and not supplied.is_relative_to(work / "input"):
            audits.append((supplied, row))
    for directory, row in audits:
        if directory.resolve() != directory or not directory.is_dir():
            continue
        for child in directory.iterdir():
            path = child / "catalogue.json"
            if (AUDIT_DIRECTORY.fullmatch(child.name) and not child.is_symlink()
                    and path not in bound_paths and not path.is_symlink() and path.is_file()
                    and generated_audit(child)):
                yield path, row


def generated_audit(directory):
    receipt = directory / "extraction.process.json"
    if receipt.is_symlink() or not receipt.is_file():
        return False
    try:
        process = json.loads(receipt.read_bytes())
    except (OSError, ValueError):
        return False
    return isinstance(process, dict) and process.get("exit_code") == 0 and process.get("stdout_file") in (
        str(directory / "extraction.stdout.txt"), str(directory / "extraction.stdout.txt.gz"),
    )


def remove_working_catalogues(run, state, result):
    for path, row in audit_catalogues(run, state):
        try:
            info = path.lstat()
            recorded = row["files"]["stdout.txt"]
            if not stat.S_ISREG(info.st_mode) or info.st_size != recorded["bytes"]:
                continue
            expected = stamp(info)
            if digest(path, expected) != recorded["sha256"]:
                continue
            archive = process_path(run, row["path"] + "/stdout.txt")
            if digest(archive, stamp(archive.lstat())) != recorded["sha256"]:
                raise ValueError(f"Frozen command output changed: {archive}")
            if stamp(path.lstat()) != expected:
                raise ValueError(f"Working catalogue changed during cleanup: {path}")
            path.unlink()
            result["removed_working_catalogues"] += 1
            result["working_catalogue_bytes"] += info.st_size
        except (OSError, ValueError) as error:
            result["warnings"].append(str(error))


def clone_groups(run, state, clones):
    groups = defaultdict(dict)
    for path, entry in indexed_process_files(run, state):
        groups[entry["bytes"], entry["sha256"]][path] = None
    sizes = {length for length, _ in groups}
    for directory, _, names in os.walk(run / "work"):
        for name in PROCESS_FILES.intersection(names):
            path = Path(directory) / name
            info = path.lstat()
            if info.st_size in sizes and stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                expected = stamp(info)
                key = info.st_size, digest(path, expected)
                if key in groups:
                    groups[key][path] = expected
    for (size, sha256), paths in groups.items():
        if len(paths) < 2:
            continue
        streams = defaultdict(list)
        for path, expected in paths.items():
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != size:
                continue
            if expected and expected != stamp(info):
                continue
            sharing = clones.info(path)
            if sharing:
                private, identity, count = sharing
                streams[(info.st_dev, identity)].append((path, stamp(info), private, count))
        if len(streams) > 1:
            yield sha256, streams


def compact_process_files(run, state, clones, temporary, result):
    for sha256, streams in clone_groups(run, state, clones):
        # Keep the stream most widely shared already. Full clones of one stream
        # have the same content, so a single hash per stream checks the bytes.
        identity, keepers = max(streams.items(), key=lambda item: item[1][0][3])
        source, source_stamp, _, _ = keepers[0]
        if digest(source, source_stamp) != sha256:
            result["warnings"].append(f"Process file differs from its manifest: {source}")
            continue
        for (device, other_identity), copies in streams.items():
            if device != identity[0] or other_identity == identity[1]:
                continue
            path, expected, _, references = copies[0]
            if references > len(copies):
                continue
            if digest(path, expected) != sha256:
                result["warnings"].append(f"Process file differs from its manifest: {path}")
                continue
            for path, expected, private, _ in copies:
                try:
                    current = clones.info(path)
                    if not current or current[1] != other_identity:
                        raise ValueError(f"Process file changed during cleanup: {path}")
                    clones.replace(source, source_stamp, path, expected, identity[1], temporary)
                    # Creating a clone can update the source's ctime.
                    source_stamp = stamp(source.lstat())
                    result["compacted_files"] += 1
                    result["private_bytes_reclaimed"] += max(private, current[0])
                except (OSError, ValueError) as error:
                    if isinstance(error, OSError) and error.errno in (errno.ENOTSUP, errno.EXDEV):
                        result["clone_support"] = "unavailable"
                        return
                    result["warnings"].append(str(error))


def cleanup_process_records(run, state):
    """Run under the Verifier run lock after a successful accepted delivery."""
    if state["role"] != "verifier":
        raise ValueError("Process cleanup is only available for Verifier runs.")
    run = Path(run).resolve(strict=True)
    root = run / "exports"
    if root.is_symlink() or (run / "work").is_symlink():
        raise ValueError("Verifier process cleanup needs local run directories.")
    result = {"compacted_files": 0, "private_bytes_reclaimed": 0, "removed_staging_dirs": 0,
              "removed_working_catalogues": 0, "working_catalogue_bytes": 0, "warnings": []}
    for path in root.iterdir():
        if EXPORT_STAGE.fullmatch(path.name) and not path.is_symlink() and path.is_dir():
            try:
                shutil.rmtree(path)
                result["removed_staging_dirs"] += 1
            except OSError as error:
                result["warnings"].append(str(error))
    remove_working_catalogues(run, state, result)
    if sys.platform == "darwin":
        with TemporaryDirectory(prefix=".process-cleanup-", dir=root) as staging:
            compact_process_files(run, state, MacFileClones(), Path(staging) / "clone", result)
    else:
        result["clone_support"] = "unavailable"
    return result
