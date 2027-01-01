"""Keep discovery within the actual package. A Lake path dependency can be a workspace root."""
from pathlib import Path
import re
import tomllib


def search_roots(row):
    root = Path(row["path"])
    # The shared base lives above Papers/, Runs/ and Books/. Never walk those
    # sibling projects while looking for approved definitions, even for a warm run.
    managed = (row.get("name") == "formalization_base" or
               ((root/"manage.py").is_file() and (root/"projects.json").is_file()))
    if managed:
        options = ("FormalizationBase.lean", "FormalizationBase")
        return [n for n in options if (root/n).exists() and not (root/n).is_symlink()]
    if row.get("kind") not in {"path","working_project"}:
        return ["."]
    config = root/"lakefile.toml"
    if not config.is_file():
        return ["."]
    try:
        libs = tomllib.loads(config.read_text(encoding="utf-8")).get("lean_lib",[])
    except (OSError,ValueError):
        return ["."]
    paths = set()
    for lib in libs:
        if not isinstance(lib,dict):
            continue
        prefix = lib.get("srcDir",".")
        if not isinstance(prefix,str):
            continue
        roots = lib.get("roots",[lib.get("name")])
        for module in roots if isinstance(roots,list) else ():
            if not isinstance(module,str) or not re.fullmatch(r"[\w']+(\.[\w']+)*",module):
                continue
            relative=Path(prefix)/Path(*module.split("."))
            if relative.is_absolute() or ".." in relative.parts:
                continue
            for name in (relative,relative.with_suffix(".lean")):
                path=root/name
                if path.exists() and path.resolve().is_relative_to(root.resolve()) and not path.is_symlink():
                    paths.add(name.as_posix())
    return sorted(paths) if paths else ["."]

