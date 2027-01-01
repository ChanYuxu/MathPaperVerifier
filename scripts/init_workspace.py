#!/usr/bin/env python3
"""Install a blank managed workspace for the Web and CLI on a new machine."""

import argparse
import json
from pathlib import Path
import shutil
import tomllib

TEMPLATES = Path(__file__).resolve().with_name("workspace")
PIN = "v4.30.0-rc2-5450b53"


def prepare(home: Path, *, dry_run: bool) -> None:
    home = home.expanduser().absolute()
    if home.is_symlink() or home.exists():
        raise ValueError("Use a new directory. Existing workspaces can be passed directly to mpv web --formalizations.")
    if home.resolve().is_relative_to(TEMPLATES.parents[1]):
        raise ValueError("Keep the workspace outside the code checkout.")
    files = ["manage.py", "FormalizationBase.lean", "lean-toolchain", "lakefile.toml", "lake-manifest.json"]
    templates = {name: TEMPLATES / (name + ".in") for name in files}
    for path in templates.values():
        if not path.is_file():
            raise ValueError(f"Missing template: {path.name}")
    config = tomllib.loads(templates["lakefile.toml"].read_text())
    manifest = json.loads(templates["lake-manifest.json"].read_text())
    revision = next(p["rev"] for p in manifest["packages"] if p["name"] == "mathlib")
    version = templates["lean-toolchain"].read_text().strip().split(":")[-1]
    if PIN != f"{version}-{revision[:7]}" or revision != config["require"][0]["rev"]:
        raise ValueError("The Lake pins and shared cache key disagree.")
    cache = home.parent / "_cache" / "lean" / PIN / "packages"
    if cache.is_symlink() or (cache.exists() and (not cache.is_dir() or any(cache.iterdir()))):
        raise ValueError("A cache already exists. Use its managed workspace or select a new data directory.")
    if not dry_run:
        home.mkdir(parents=True, exist_ok=False)
        cache.mkdir(parents=True, exist_ok=True)
        for name, path in templates.items():
            shutil.copyfile(path, home / name)
        (home / "projects.json").write_text('{"projects": {}}\n')
        (home / ".lake").mkdir()
        (home / ".lake/packages").symlink_to(cache.resolve(), target_is_directory=True)
    print(json.dumps({"workspace": str(home), "packages": str(cache), "mathlib": revision,
                      "toolchain": version, "dry_run": dry_run}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--dry-run", action="store_true", help="Check the templates and paths without writing.")
    args = parser.parse_args()
    try:
        prepare(args.workspace, dry_run=args.dry_run)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
