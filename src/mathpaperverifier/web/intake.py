"""Small, local upload surface. The client never supplies a controller, executable or filesystem path."""
from base64 import b64decode
import binascii
from io import BytesIO
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import unicodedata
import zipfile

from ..core.contracts import require, ContractError
from ..core.files import IGNORED, inside
from ..pipeline.bundles import safe_names

UPLOAD = 32 * 1024**2
EXPANDED = 96 * 1024**2
MAX_FILES = 1800
MANUSCRIPT = {".tex",".sty",".cls",".bib",".bst",".bbl",".cfg",".def",".clo",".fd",".tikz",
              ".png",".jpg",".jpeg",".svg",".eps",".pdf",".txt",".md",".csv",".dat",".json"}
SKIP = IGNORED | {"__MACOSX",".idea",".vscode",".codex",".agents",".claude"}


def _name(name):
    require(isinstance(name,str) and name and len(name)<=500 and not re.search(r"[\\:\x00-\x1f]", name)
            and not name.startswith("/") and all(x not in ("",".","..") for x in name.split("/")),
            "Only relative paths inside the uploaded archive are allowed.")
    return unicodedata.normalize("NFC",name)


def unpack(packet, root, *, project=False):
    require(isinstance(packet,dict) and set(packet)=={"name","data"}, "Choose a manuscript or project file.")
    name = _name(packet["name"])
    require("/" not in name and isinstance(packet["data"],str) and len(packet["data"])<=UPLOAD*4//3+4,
            "File name or upload too large.")
    try:
        payload = b64decode(packet["data"],validate=True)
    except binascii.Error as exc:
        raise ContractError("Invalid upload encoding.") from exc
    require(0<len(payload)<=UPLOAD,"Upload is empty or larger than 32 MiB.")
    root.mkdir(parents=True,exist_ok=False)
    if not name.lower().endswith(".zip"):
        require(not project and Path(name).suffix.lower() in {".tex",".pdf"}, "Choose a TeX, PDF or ZIP file.")
        (root/name).write_bytes(payload)
        return [name]
    members, names, size = [], set(), 0
    try:
        with zipfile.ZipFile(BytesIO(payload)) as archive:
            require(len(archive.infolist())<=MAX_FILES, "Too many ZIP entries.")
            for entry in archive.infolist():
                kind=stat.S_IFMT(entry.external_attr >> 16)
                require(kind in (0,stat.S_IFREG,stat.S_IFDIR) and not entry.flag_bits & 1,
                        "No links, device files or encrypted ZIP entries.")
                name = entry.filename
                while name.startswith("./"):
                    name = name[2:]
                if not name and entry.is_dir():
                    continue
                path = _name(name.rstrip("/") if entry.is_dir() else name)
                if entry.is_dir() or set(PurePosixPath(path).parts) & SKIP:
                    continue
                require(path.casefold() not in names, "Repeated ZIP path.")
                names.add(path.casefold())
                safe_names([path])
                if not project:
                    require(Path(path).suffix.lower() in MANUSCRIPT,"Unsupported manuscript attachment: "+path)
                size += entry.file_size
                require(size<=EXPANDED, "Expanded files exceed the 96 MiB limit.")
                destination=inside(root,path,exists=False)
                destination.parent.mkdir(parents=True,exist_ok=True)
                with archive.open(entry) as source, destination.open("xb") as target:
                    shutil.copyfileobj(source,target,1024*64)
                require(destination.stat().st_size == entry.file_size,"ZIP entry size mismatch.")
                members.append(path)
    except (zipfile.BadZipFile,NotImplementedError,RuntimeError) as exc:
        raise ContractError("Cannot read this archive.") from exc
    require(members,"Empty ZIP archive.")
    return sorted(members)


def main_file(root, files, requested=""):
    if requested:
        require(_name(requested) in files and requested.lower().endswith((".tex",".pdf")),
                "The specified entrypoint is missing.")
        return requested
    tex=[n for n in files if n.lower().endswith(".tex")]
    if len(tex)==1:
        return tex[0]
    likely = [n for n in tex if re.search(r"(?m)^\s*\\documentclass\b", inside(root,n).read_text(encoding="utf8"))]
    pdfs = [n for n in files if n.lower().endswith(".pdf")]
    if not tex and len(pdfs)==1:
        return pdfs[0]
    require(len(likely)==1, "Select an unambiguous TeX or PDF entrypoint inside the ZIP.")
    return likely[0]


def managed_edition(home, root, paper, version, entry, files, scope):
    cmd = [sys.executable, str(home/"manage.py"), "new", "paper", paper, "--version", version,
           "--module","Manuscript"+version.split("-")[-1].capitalize(),
           "--source",str(inside(root,entry)), "--scope",scope]
    proc = subprocess.run(cmd, cwd=home,stdin=subprocess.DEVNULL,capture_output=True, text=True,timeout=60)
    require(proc.returncode==0, "Cannot create managed edition. "+proc.stderr[-300:])
    project=inside(home, f"Papers/{paper}/{version}")
    source=project/"source"
    # manage.py freezes the entry file by basename. Preserve all include paths in the manuscript tree.
    if PurePosixPath(entry).parent != PurePosixPath("."):
        source=project/"manuscript"
        source.mkdir()
    for path in files:
        incoming=inside(root,path)
        target=inside(source,path,exists=False)
        if not target.exists():
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(incoming,target)
        require(incoming.read_bytes()==target.read_bytes(),"Source changed while creating the managed edition.")
    return project,source


def import_project(packet, edition):
    root=edition/"external"
    names=unpack(packet, root, project=True)
    parents = [PurePosixPath(n).parent for n in names if PurePosixPath(n).name=="lean-toolchain"]
    candidates = [p for p in parents if (root/p/"lake-manifest.json").is_file()
                  and sum((root/p/name).is_file() for name in ("lakefile.toml","lakefile.lean"))==1]
    require(candidates, "A Lean project requires lean-toolchain, one Lake configuration and lake-manifest.json.")
    shallowest = min(len(c.parts) for c in candidates)
    roots = [p for p in candidates if len(p.parts)==shallowest]
    require(len(roots)==1, "The archive contains several Lean projects. Choose one.")
    return root/roots[0]
