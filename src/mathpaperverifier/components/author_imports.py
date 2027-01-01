"""Find candidate narrow Lean imports in one source scan per pinned library.

This is navigation for the author only. A .ilean hit is an index location,
never evidence that a declaration is available with the requested type.
"""
from collections import defaultdict
import json
from pathlib import Path
import re
import shutil
import subprocess

from ..core.contracts import digest, load_json, require, write_json
from ..core.files import inside, file_sha256


_WORD = r"[\w'\u0300-\u036f]+[!?]?"
_HEAD = (r"^\s*(?:@\[[^\]\n]*\]\s*)*"
         r"(?:(?:noncomputable|scoped|local|protected|public|private|unsafe|meta|partial)\s+)*"
         r"(?:theorem|lemma|def|abbrev|instance|class|inductive|structure|opaque|axiom)\s+")


def import_advice(request, record):
    """Report only the actual costly, directly compiled module to its primary author."""
    from .lean import source_display_tool
    argv = record.get("argv", [])
    if (not request.direct or not argv or argv[-1] not in request.modules.values()
            or record.get("elapsed_seconds", 0) < 15):
        return {}
    relative = argv[-1]
    reply = {}
    if (re.fullmatch(r"(?:[\w']+/)*[\w']+\.lean", relative)
            and (request.project.parent/".runtime/AuthorFrontend.lean").is_file()):
        reply["draft_feedback"] = {
            "file": relative, "compile_seconds": record["elapsed_seconds"], "advisory_only": True,
            "argv": ["python3", "mpv_probe.py", "--once", relative],
            "guidance": "This is the actual slow failed file. Check one edit with current imports. "
                        "Use incremental_lean_check on this file when clean, then retry the original target."}
    try:
        raw = inside(request.project, relative).read_text(encoding="utf-8")
        if "Mathlib" not in source_display_tool().lean_imports(raw):
            return reply
    except (OSError, ValueError):
        return {}
    return {**reply, "wide_import": {"file": relative, "compile_seconds": record["elapsed_seconds"],
            "advisory_only": True, "guidance": "This file imports all of Mathlib. Consider targeted modules "
            "from lean_libraries.imports before more edits. Verify any change in Lean."}}


def _compiled(index, root, path, module):
    """Read a matching module index at most once. Incomplete data is optional."""
    key = (root, path)
    if key not in index:
        index[key] = {}
        meta = root / ".lake/build/lib/lean" / path.with_suffix(".ilean")
        try:
            if (meta.is_file() and meta.resolve().is_relative_to(root)
                    and meta.stat().st_size <= 16 << 20):
                data = json.loads(meta.read_bytes())
                if (isinstance(data, dict) and data.get("module") == module
                        and data.get("version") == 5 and isinstance(data.get("decls"), dict)):
                    index[key] = data["decls"]
        except (ValueError, OSError):
            pass
    return index[key]


def _search(root,command,index=None):
    """Cache only positive navigation hits in pinned sources. Re-read .ilean on every query."""
    def sources(lines):
        paths = {line.partition("\x00")[0] for line in lines}
        if not paths or len(paths)>48 or any(not p.endswith(".lean") for p in paths):
            return {}
        return {p:file_sha256(inside(root,p)) for p in paths}
    if index and index.is_file():
        try:
            saved = load_json(index)
            if saved["sources"] and sources(saved["lines"])==saved["sources"]:
                return saved["lines"]
        except (OSError,ValueError,KeyError,TypeError,AttributeError):
            pass
    result = subprocess.run(command, cwd=root, capture_output=True, timeout=25, check=False)
    require(result.returncode in (0, 1), "Could not search the pinned library " + root.name)
    lines = sorted(result.stdout.decode("utf-8", "replace").splitlines())
    if index and lines and len(lines)<=512:
        try:
            if bindings := sources(lines):
                write_json(index,{"lines":lines,"sources":bindings})
        except (OSError,ValueError):
            pass
    return lines


def imports_for(plan, query, library=None, *, work=None):
    """Prefer qualified identifiers. Keep absent and ambiguous selections visible."""
    keys = list(dict.fromkeys(re.split(r"[\s,]+", query.strip(" \t\n,"))))
    require(1 <= len(keys) <= 16 and len(query) <= 640
            and all(re.fullmatch(_WORD + r"(?:\." + _WORD + r")*", s) for s in keys),
            "Give 1 to 16 ordinary Lean declaration names separated by spaces or commas.")
    installed = [r for r in plan["libraries"] if r["kind"] != "working_project"
                 and (library is None or r["name"] == library)]
    require(installed, "Choose a dependency from the current Lake lockfile.")
    rg = shutil.which("rg")
    require(rg, "Local import lookup needs ripgrep (rg).")
    targets = defaultdict(list)
    for key in keys:
        targets[key.rsplit(".", 1)[-1]].append(key)
    alternatives = "|".join(re.escape(s) for s in sorted(targets, key=lambda t: (-len(t), t)))
    pattern = _HEAD + r"((?:[\w']+\.)*(?:" + alternatives + r"))(?:[^\w'.!?]|$)"
    grab = re.compile(pattern)
    found = defaultdict(list)
    cache, incomplete = {}, set()
    missing = []
    for row in installed:
        if not row.get("available", True):
            missing.append(row["name"])
            continue
        root = Path(row["path"]).resolve()
        from .library_scope import search_roots
        roots=search_roots(row)
        if not roots:
            continue
        command = [rg, "--no-config", "--no-heading", "--color=never", "--null", "--with-filename",
                   "--line-number", "--only-matching", "--glob", "*.lean", "--", pattern, *roots]
        index = None
        if work and row["kind"]=="git" and re.fullmatch(r"[0-9a-f]{40}",row.get("revision") or ""):
            identity = digest([plan["toolchain"],plan["lockfile_sha256"],row,command])
            index = inside(work,".runtime/import-hints/"+identity+".json",exists=False)
        for line in _search(root,command,index):
            loc, sep, hit = line.partition("\x00")
            lineno, _, code = hit.partition(":")
            match = grab.match(code)
            if not sep or not lineno.isdigit() or not match:
                continue
            path = Path(loc)
            module = ".".join(path.with_suffix("").parts)
            if (path.is_absolute() or ".." in path.parts or path.suffix != ".lean"
                    or not all(part.isidentifier() for part in path.with_suffix("").parts)):
                continue
            raw = match[1].removeprefix("_root_.")
            leaf = raw.rsplit(".", 1)[-1]
            for key in targets[leaf]:
                if len(found[key]) >= 8:
                    incomplete.add(key)
                    continue
                kind = "source"
                if "." in key and raw != key:
                    if not key.endswith("." + raw):
                        continue
                    if (root, path) not in cache and len(cache) >= 96:
                        incomplete.add(key)
                        continue
                    pos = _compiled(cache, root, path, module).get(key)
                    if not (isinstance(pos, list) and len(pos) == 8 and type(pos[4]) is int
                            and pos[4]+1 == int(lineno)):
                        continue
                    kind = "source_and_index"
                found[key].append({"name": key, "source_spelling": raw, "module_hint": module, "library": row["name"],
                                   "revision": row["revision"], "line": int(lineno), "evidence": kind})
    return {"toolchain": plan["toolchain"], "lockfile_sha256": plan["lockfile_sha256"],
            "authority": "local-source-candidates", "requires_lean_check": True,
            "matches": {k: found[k] for k in keys}, "truncated": sorted(incomplete), "unavailable": missing,
            "ambiguous": [k for k in keys if len(found[k]) > 1],
            "not_located": [k for k in keys if not found[k]]}
