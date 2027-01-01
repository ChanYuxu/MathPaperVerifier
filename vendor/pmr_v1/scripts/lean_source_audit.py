#!/usr/bin/env python3
"""Scan project bytes for forbidden Lean source tokens, with located evidence.

This lexical scan is not a Lean parser, a transitive declaration/axiom audit,
or kernel replay. Those checks are required separately. ``complete`` means the
included files were read and lexically scanned, not that their proofs are valid.
Positions are one-based Unicode code-point lines and columns. Strings/comments
and guillemet-quoted identifiers are ignored; standard s!/m! interpolation
expressions remain code. No Lean process or third-party package is invoked.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import unicodedata


SCHEMA_VERSION = "pmr-lean-placeholder-scan/1"
FORBIDDEN = frozenset({"sorry", "admit", "axiom", "sorryAx"})
# Keep this identical to scripts/research.py's input snapshot exclusions.
SKIP = frozenset({".git", ".lake", ".venv", "node_modules", "__pycache__",
                  ".DS_Store", ".runtime", "workspace", ".env", "auth.json"})
ROOT_CONFIGS = frozenset({"lean-toolchain", "lakefile.toml", "lakefile.lean",
                          "lake-manifest.json"})
CHAR_LITERAL = re.compile(r"'(?:[^'\\\r\n]|\\(?:[nrt\\\"']|x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}))'")


def _identifier_char(character: str) -> bool:
    return (character.isalnum() or character in "_!?'"
            or unicodedata.category(character) in {"Mn", "Mc"}
            or "\u2070" <= character <= "\u209f")


class _Lexer:
    def __init__(self, text: str, path: str):
        self.text, self.path, self.position = text, path, 0
        self.lines = [0] + [index + 1 for index, char in enumerate(text) if char == "\n"]
        self.findings, self.errors = [], []

    def location(self, position: int) -> dict:
        line = bisect_right(self.lines, position)
        return {"path": self.path, "line": line,
                "column": position - self.lines[line - 1] + 1}

    def error(self, message: str, position: int) -> None:
        self.errors.append(self.location(position) | {"message": message})

    def block_comment(self) -> None:
        start, depth = self.position, 1
        self.position += 2
        while self.position < len(self.text):
            if self.text.startswith("/-", self.position):
                depth += 1
                self.position += 2
            elif self.text.startswith("-/", self.position):
                depth -= 1
                self.position += 2
                if depth == 0:
                    return
            else:
                self.position += 1
        self.error("Unterminated block comment.", start)

    def quoted_identifier(self) -> None:
        start = self.position
        end = self.text.find("»", start + 1)
        if end < 0:
            self.error("Unterminated quoted identifier.", start)
            self.position = len(self.text)
        else:
            self.position = end + 1

    def raw_string(self) -> bool:
        start, quote = self.position, self.position + 1
        while quote < len(self.text) and self.text[quote] == "#":
            quote += 1
        if quote >= len(self.text) or self.text[quote] != '"':
            return False
        delimiter = '"' + "#" * (quote - start - 1)
        end = self.text.find(delimiter, quote + 1)
        if end < 0:
            self.error("Unterminated raw string.", start)
            self.position = len(self.text)
        else:
            self.position = end + len(delimiter)
        return True

    def string(self, *, interpolated: bool = False) -> None:
        start = self.position
        self.position += 3 if interpolated else 1
        while self.position < len(self.text):
            char = self.text[self.position]
            if char == "\\":
                self.position = min(self.position + 2, len(self.text))
            elif char == '"':
                self.position += 1
                return
            elif interpolated and char == "{":
                opening = self.position
                self.position += 1
                if not self.code(interpolation=True):
                    self.error("Unterminated string interpolation.", opening)
                    return
            else:
                self.position += 1
        self.error("Unterminated string.", start)

    def code(self, *, interpolation: bool = False) -> bool:
        braces = 0
        while self.position < len(self.text):
            start = self.position
            char = self.text[start]
            if self.text.startswith("--", start):
                end = self.text.find("\n", start + 2)
                self.position = len(self.text) if end < 0 else end
            elif self.text.startswith("/-", start):
                self.block_comment()
            elif char == "«":
                self.quoted_identifier()
            elif char == "r" and self.raw_string():
                pass
            elif self.text.startswith(('s!"', 'm!"'), start):
                self.string(interpolated=True)
            elif char == '"':
                self.string()
            elif char == "'" and (literal := CHAR_LITERAL.match(self.text, start)):
                self.position = literal.end()
            elif _identifier_char(char):
                self.position += 1
                while self.position < len(self.text) and _identifier_char(self.text[self.position]):
                    self.position += 1
                token = self.text[start:self.position]
                if token in FORBIDDEN:
                    self.findings.append(self.location(start) | {"token": token})
            elif interpolation and char == "}":
                self.position += 1
                if braces == 0:
                    return True
                braces -= 1
            else:
                if interpolation and char == "{":
                    braces += 1
                self.position += 1
        return not interpolation


def scan_text(text: str, path: str = "<source>") -> dict:
    """Return located ``findings`` and lexical ``errors`` for one UTF-8 text."""
    lexer = _Lexer(text, path)
    try:
        lexer.code()
    except RecursionError:
        lexer.error("Interpolation nesting exceeds the scanner's recursion limit.", lexer.position)
    return {"findings": lexer.findings, "errors": lexer.errors}


def scan_project(project_root: str | Path) -> dict:
    """Read/hash the included project tree and scan every included .lean file.

    Symlinks anywhere in the non-excluded tree are errors, including dangling
    links. Root pins/manifest and a root Lake file are required. Other files are
    traversed for symlink checks but are neither hashed nor interpreted.
    """
    root = Path(project_root).expanduser().absolute()
    scanned, findings, errors = {}, [], []

    def error(path: str, message: str) -> None:
        errors.append({"path": path, "message": message})

    def walk(directory: Path) -> None:
        try:
            with os.scandir(directory) as entries:
                children = sorted(entries, key=lambda entry: entry.name)
        except OSError as exc:
            error(directory.relative_to(root).as_posix(), f"Cannot list directory: {exc}")
            return
        for entry in children:
            if entry.name in SKIP:
                continue
            path = Path(entry.path)
            relative = path.relative_to(root).as_posix()
            try:
                if entry.is_symlink():
                    error(relative, "Symlinks are excluded from audit evidence.")
                elif entry.is_dir(follow_symlinks=False):
                    walk(path)
                elif entry.is_file(follow_symlinks=False):
                    if path.suffix != ".lean" and relative not in ROOT_CONFIGS:
                        continue
                    data = path.read_bytes()
                    scanned[relative] = hashlib.sha256(data).hexdigest()
                    if path.suffix == ".lean":
                        try:
                            result = scan_text(data.decode("utf-8"), relative)
                        except UnicodeDecodeError as exc:
                            error(relative, f"Lean source is not UTF-8: {exc}")
                        else:
                            findings.extend(result["findings"])
                            errors.extend(result["errors"])
                else:
                    error(relative, "Unsupported filesystem entry.")
            except OSError as exc:
                error(relative, f"Cannot inspect/read entry: {exc}")

    try:
        if root.is_symlink():
            error(".", "Project root cannot be a symlink.")
        elif not root.is_dir():
            error(".", "Project root is missing or is not a directory.")
        else:
            walk(root)
    except OSError as exc:
        error(".", f"Cannot inspect project root: {exc}")

    for required in ("lean-toolchain", "lake-manifest.json"):
        if required not in scanned:
            error(required, "Required root project file was not read.")
    if not ({"lakefile.toml", "lakefile.lean"} & scanned.keys()):
        error(".", "A root lakefile.toml or lakefile.lean is required.")
    if not any(name.endswith(".lean") for name in scanned):
        error(".", "No Lean source file was read.")

    return {"schema_version": SCHEMA_VERSION, "complete": not errors,
            "source_hashes": sorted(set(scanned.values())),
            "scanned_files": dict(sorted(scanned.items())),
            "findings": findings, "errors": errors}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_root", type=Path, help="Root of the Lean project to audit.")
    args = parser.parse_args(argv)
    result = scan_project(args.project_root)
    json.dump(result, sys.stdout, ensure_ascii=False, sort_keys=True, indent=2)
    sys.stdout.write("\n")
    return 2 if not result["complete"] else 1 if result["findings"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
