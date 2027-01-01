"""Expose local library entrypoints from the author's Lake configuration."""
from pathlib import Path
import json
import re
import shutil
import subprocess

from ..core.contracts import load_json, require
from ..core.files import file_sha256
from .author_feedback import active_author


def library_plan(project):
    lock = project / "lake-manifest.json"
    pin = project / "lean-toolchain"
    manifest = load_json(lock) if lock.is_file() else {}
    packages = Path(manifest.get("packagesDir", ".lake/packages"))
    libraries = [{"name": "project", "kind": "working_project", "path": str(project), "revision": None}]
    for row in manifest.get("packages", []):
        if row["type"] == "path":
            directory = project / row["dir"]
        elif row["type"] == "git":
            directory = project / packages / row["name"]
        else:
            continue
        libraries.append({"name": row["name"], "kind": row["type"], "path": str(directory.resolve()),
                          "revision": row.get("rev"), "available": directory.is_dir()})
    return {"schema": "mpv-author-library-plan/1", "toolchain": pin.read_text().strip() if pin.is_file() else None,
            "lockfile_sha256": file_sha256(lock) if lock.is_file() else None,
            "libraries": libraries, "authority": "local-source-candidates"}


def find_declarations(run, attempt, query, library=None, *, imports=False, brief=False):
    work, project = active_author(run, attempt)
    plan = library_plan(project)
    if imports:
        from .author_imports import imports_for
        hints = imports_for(plan, query, library, work=work if brief else None)
        if brief:
            hints["matches"] = {key:[{k:r[k] for k in ("library","module_hint","line","evidence")} for r in rows]
                                for key,rows in hints["matches"].items()}
        return hints
    terms = re.findall(r"[A-Za-z_0-9]+", query)
    require(terms and len(terms) <= 6 and 3 <= sum(map(len, terms)) <= 120,
            "Provide up to six words totaling at least three characters from a Lean declaration name.")
    rg = shutil.which("rg")
    require(rg, "Local declaration lookup needs ripgrep (rg).")
    prefix = r"^\s*(?:(?:private|protected|noncomputable|scoped|local)\s+)*(?:theorem|lemma|def|abbrev|inductive|structure|class)\s+"
    terms_pattern = "|".join(map(re.escape, terms))
    pattern = prefix + r"[\w'.]*(" + terms_pattern + r")[\w'.]*"
    choices = [row for row in plan["libraries"] if library is None or row["name"] == library]
    require(choices, "Choose a library from the current Lake lockfile.")
    from .library_scope import search_roots
    matches = []
    for row in choices:
        if not row.get("available", True):
            continue
        root = Path(row["path"])
        roots=search_roots(row)
        if not roots:
            continue
        found = subprocess.run([rg, "--no-config", "--json", "--ignore-case", "--glob", "*.lean", "--max-count", "20", "--", pattern, *roots],
                               cwd=root, capture_output=True, text=True, timeout=25, check=False)
        require(found.returncode in (0, 1), "The local library could not be searched: " + row["name"])
        for line in found.stdout.splitlines():
            event = json.loads(line)
            if event["type"] != "match":
                continue
            data = event["data"]
            loc, declaration = data["path"].get("text"), data["lines"].get("text")
            if not loc or not declaration:
                continue
            number = data["line_number"]
            match = re.match(prefix + r"([\w'.]+)", declaration)
            if match is None:
                continue
            name = match[1]
            path = Path(loc)
            if path.suffix != ".lean":
                continue
            relevance = sum(word.casefold() in name.casefold() for word in terms)
            candidate = {"library": row["name"], "revision": row["revision"], "name": name, "file": path.as_posix(),
                         "line": int(number), "module_hint": ".".join(path.with_suffix("").parts), "preview": declaration.strip()[:240]}
            matches.append((-relevance, row["name"] != "project", path.as_posix(), int(number), candidate))
    matches.sort(key=lambda entry: entry[:4])
    if brief:
        return {"matches":[{k:row[k] for k in ("name","library","module_hint","line")}
                           for *_,row in matches[:8]],"additional":max(0,len(matches)-8),
                "authority":plan["authority"],"requires_lean_check":True}
    return {"toolchain": plan["toolchain"], "lockfile_sha256": plan["lockfile_sha256"],
            "matches": [entry[4] for entry in matches[:40]], "authority": plan["authority"]}
