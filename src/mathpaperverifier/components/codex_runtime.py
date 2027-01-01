"""Private native CLI for a run that outlives a desktop application update."""
from pathlib import Path
import os
import subprocess

from ..core.contracts import ContractError, digest, require
from ..core.files import freeze_tree, inside, tree_manifest, read_json_at


BUNDLE = "CodexCLI.app"
PROGRAM = "Contents/MacOS/codex"
RELATIVE = "rules/runtime/codex/" + BUNDLE
PACKAGE = "codex-cli"
DESCRIPTOR = "codex-package.json"
HOST = "bin/codex-code-mode-host"
BINARIES = (BUNDLE + "/" + PROGRAM, "bin/codex", HOST, "codex-path/rg")


def _packaged(manifest):
    return DESCRIPTOR in manifest["files"]


def relative_executable(manifest):
    suffix = (PACKAGE + "/" if _packaged(manifest) else "") + BUNDLE + "/" + PROGRAM
    return "rules/runtime/codex/" + suffix


def _check_package(root):
    descriptor = read_json_at(root, DESCRIPTOR)
    require(descriptor.get("layoutVersion") == 1 and descriptor.get("entrypoint") == "bin/codex"
            and descriptor.get("pathDir") == "codex-path" and descriptor.get("resourcesDir") == "codex-resources",
            "Unrecognized desktop Codex CLI package. Check the installed command runtime.")
    for name in BINARIES:
        path = root / name
        require(path.is_file() and not path.is_symlink() and os.access(path,os.X_OK),
                "Incomplete Codex CLI package. Missing executable " + name)


def restore_modes(settings, manifest):
    """Reapply only known CLI executable modes after a generic byte copy."""
    root = settings / (PACKAGE if _packaged(manifest) else BUNDLE)
    for name in BINARIES if _packaged(manifest) else (PROGRAM,):
        require(name in manifest["files"],"Missing frozen Codex executable " + name)
        inside(root,name).chmod(0o500)


def probe_code_host(root):
    """Open a local stdio transport and require its HTTP/2 SETTINGS, without a model or account."""
    preface = b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n" + bytes.fromhex("000000040000000000")
    try:
        run = subprocess.run([str(inside(root,HOST)), "--listen", "grpc+stdio://"],
                             cwd=root, input=preface, capture_output=True, timeout=12)
    except (OSError,subprocess.TimeoutExpired) as error:
        raise ContractError("Could not start the packaged Codex command host.") from error
    frame = run.stdout
    require(run.returncode == 0 and len(frame) >= 9 and frame[3:9] == b"\x04\x00\x00\x00\x00\x00"
            and len(frame) >= 9 + int.from_bytes(frame[:3],"big"),
            "Codex command host failed its local startup handshake. No model work was dispatched.")


def pin_desktop_cli(settings, executable):
    """Clone only the installed native CLI bundle, never an application or account home."""
    if not executable:
        return None
    path = Path(executable).resolve(strict=True)
    if path.parts[-4:] != (BUNDLE, "Contents", "MacOS", "codex"):
        # A PATH wrapper can depend on the original installation layout.
        return None
    source = path.parents[2]
    require(os.access(path,os.X_OK) and (source / "Contents/Info.plist").is_file(),
            "The selected Codex CLI bundle is incomplete.")
    # Current desktop packages resolve the command host through a sibling
    # manifest above the signed app. Copying only the app leaves --version
    # usable but makes every shell command in a real session fail.
    if source.parent.name == PACKAGE or (source.parent / DESCRIPTOR).is_file():
        source = source.parent
        require((source / DESCRIPTOR).is_file(), "Missing desktop Codex CLI package description.")
        _check_package(source)
        require({p.name for p in source.iterdir()} <= {BUNDLE, DESCRIPTOR, "bin", "codex-path",
                                                      "codex-resources", ".DS_Store"},
                "Unexpected files next to the Codex CLI. Only a dedicated package may be frozen.")
        root = settings / PACKAGE
    else:
        root = settings / BUNDLE
    manifest = freeze_tree(source,root)
    restore_modes(settings,manifest)
    verify_desktop_cli(settings,manifest)
    if _packaged(manifest):
        probe_code_host(root)
        verify_desktop_cli(settings,manifest)
    return manifest


def verify_desktop_cli(settings, manifest):
    """Compare all signed resources and the binary before every launch."""
    packaged = _packaged(manifest)
    name = PACKAGE if packaged else BUNDLE
    root = inside(settings,name)
    entry = BINARIES[0] if packaged else PROGRAM
    program = inside(root,entry)
    require(not (settings / name).is_symlink() and root.is_dir() and os.access(program,os.X_OK)
            and entry in manifest["files"] and tree_manifest(root) == manifest["files"]
            and digest(manifest["files"]) == manifest["sha256"],
            "The frozen Codex CLI bundle changed. Restore the recorded bytes or start a new run.")
    if packaged:
        _check_package(root)
    return str(program)
