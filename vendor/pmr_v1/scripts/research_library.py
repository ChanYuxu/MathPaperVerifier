#!/usr/bin/env python3
"""Rebuildable local evidence/fact retrieval; never an authority or proof gate."""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
from urllib.parse import quote

APP_ID = 0x504D524C
SCHEMA = 1
TEXT = {".txt", ".md", ".tex", ".lean", ".bib"}


def canonical_system_path(path):
    path = Path(os.path.abspath(path))
    # macOS exposes its normal temporary roots through these fixed OS aliases.
    if sys.platform == "darwin":
        for name in ("tmp", "var"):
            alias, target = Path("/") / name, Path("/private") / name
            if path.is_relative_to(alias) and alias.is_symlink() and alias.resolve() == target:
                return target / path.relative_to(alias)
    return path


def fingerprint(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def source_path(value, base):
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = base / path
    path = canonical_system_path(path)
    # Check the supplied path before resolving it; caches must not follow links.
    for part in [path, *path.parents]:
        if part.is_symlink():
            raise ValueError(f"Symlink source is not supported: {path}")
    if not path.is_file():
        raise ValueError(f"Source file is missing: {path}")
    return path.resolve()


def chunks(text):
    """Keep physical PDF pages and exact line locations, including long lines."""
    pages = text.split("\f")
    for page, body in enumerate(pages, 1):
        lines = body.splitlines()
        for start in range(0, len(lines), 40):
            excerpt = "\n".join(lines[start:start + 50])
            if excerpt.strip():
                yield excerpt, {"page": page if len(pages) > 1 else None,
                                "line_start": start + 1, "line_end": min(start + 50, len(lines))}


def document_rows(spec, base):
    path = source_path(spec["path"], base)
    before = fingerprint(path)
    if spec.get("sha256") and spec["sha256"] != before:
        raise ValueError(f"Source hash mismatch: {path}")
    if path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError(f"Use a scoped text extract for files over 32 MiB: {path}")
    if path.suffix.lower() == ".pdf":
        result = subprocess.run(["pdftotext", "-layout", str(path), "-"],
                                capture_output=True, timeout=45, check=True)
        text = result.stdout.decode("utf-8")
    elif path.suffix.lower() in TEXT:
        text = path.read_text(encoding="utf-8")
    else:
        raise ValueError(f"Unsupported source type: {path.suffix}")
    if fingerprint(path) != before:
        raise ValueError(f"Source changed while indexing: {path}")
    for body, location in chunks(text):
        yield {"kind": "source", "title": spec.get("title") or path.stem,
               "body": body, "path": str(path), "sha256": before,
               "url": spec.get("url"), "source_locator": spec.get("locator"), **location}


def fact_rows(value, base):
    path = source_path(value, base)
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Use a scoped candidate below 16 MiB.")
    before = fingerprint(path)
    candidate = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(candidate, dict) or not isinstance(candidate.get("claims"), list) or not candidate.get("target_statement"):
        raise ValueError("Fact input needs a complete target_statement and claims array.")
    for index, claim in enumerate(candidate["claims"]):
        if not isinstance(claim, dict) or not claim.get("statement"):
            raise ValueError("A fact must retain its exact statement.")
        target_assumptions, claim_assumptions = candidate.get("assumptions"), claim.get("assumptions")
        assumptions = None if target_assumptions is None and claim_assumptions is None else {
            "target": target_assumptions, "claim": claim_assumptions}
        context = {"target_statement": candidate["target_statement"],
                   "definitions": candidate.get("definitions", {}),
                   "claim_definitions": claim.get("definitions"),
                   "assumptions": assumptions,
                   "dependencies": claim.get("dependencies", []),
                   "proof": claim.get("proof", ""), "claim_id": claim.get("id"),
                   "sources": candidate.get("sources", []),
                   "claim_sources": claim.get("sources", []),
                   "input_status": claim.get("status", "candidate")}
        # A saved 'proved' label is metadata, never a reusable proof certificate.
        yield {"kind": "fact", "title": claim.get("title") or claim.get("id") or "Mathematical claim",
               "statement": claim["statement"],
               "body": claim["statement"] + "\n" + json.dumps(context, ensure_ascii=False),
               "path": str(path), "sha256": before, "json_pointer": f"/claims/{index}",
               "context": context}
    if fingerprint(path) != before:
        raise ValueError(f"Candidate changed while indexing: {path}")


def connect_readonly(path):
    connection = sqlite3.connect("file:" + quote(str(Path(path).resolve())) + "?mode=ro", uri=True)
    if connection.execute("PRAGMA application_id").fetchone()[0] != APP_ID:
        connection.close()
        raise ValueError("Not a PersonalMathResearch retrieval cache.")
    return connection


def build(database, source_manifest=None, facts=()):
    database = canonical_system_path(Path(database).expanduser())
    for part in [database, *database.parents]:
        if part.is_symlink():
            raise ValueError("The retrieval cache must not use symlinks.")
        if (part / "run.json").is_file() and not database.is_relative_to(part / "work"):
            raise ValueError("Put caches outside immutable run records or inside work/.")
    sources = []
    if source_manifest:
        manifest = source_path(source_manifest, Path.cwd())
        value = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(value, dict) or not isinstance(value.get("documents"), list):
            raise ValueError("The source manifest needs a documents array.")
        sources = [(spec, manifest.parent) for spec in value["documents"]]
    paths = {source_path(spec["path"], base) for spec, base in sources}
    paths.update(source_path(path, Path.cwd()) for path in facts)
    if database.resolve() in paths:
        raise ValueError("A cache cannot replace a source.")
    if database.exists():
        with closing(connect_readonly(database)) as previous:
            if previous.execute("PRAGMA user_version").fetchone()[0] != SCHEMA:
                raise ValueError("Unsupported retrieval cache schema.")
    database.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".research-library-", suffix=".sqlite", dir=database.parent)
    os.close(fd)
    count = 0
    try:
        with closing(sqlite3.connect(temporary)) as connection, connection:
            connection.execute(f"PRAGMA application_id={APP_ID}")
            connection.execute(f"PRAGMA user_version={SCHEMA}")
            connection.execute("CREATE TABLE evidence (id INTEGER PRIMARY KEY, record TEXT NOT NULL)")
            connection.execute("CREATE VIRTUAL TABLE search USING fts5(title, body, tokenize='unicode61 remove_diacritics 2')")
            def add(rows):
                nonlocal count
                for row in rows:
                    count += 1
                    connection.execute("INSERT INTO evidence VALUES (?, ?)", (count, json.dumps(row, ensure_ascii=False)))
                    connection.execute("INSERT INTO search(rowid,title,body) VALUES (?,?,?)", (count, row["title"], row["body"]))
            for spec, base in sources:
                add(document_rows(spec, base))
            for path in facts:
                add(fact_rows(path, Path.cwd()))
            if not count:
                raise ValueError("No readable source passages or facts were found.")
        os.replace(temporary, database)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return {"database": str(database), "indexed_passages": count,
            "role": "derived_retrieval_cache", "acceptance": False}


def search(database, query, kind=None, limit=8):
    terms = list(dict.fromkeys(re.findall(r"\w+", query, re.UNICODE)))[:24]
    if not terms or not 1 <= limit <= 50 or kind not in (None, "source", "fact"):
        raise ValueError("Provide a nonempty query and a limit between 1 and 50.")
    expression = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
    omitted, results, checked, seen = [], [], {}, set()
    with closing(connect_readonly(database)) as connection:
        kind_clause = " AND json_extract(e.record, '$.kind') = ?" if kind else ""
        kind_args = [kind] if kind else []
        # unicode61 does not segment CJK sentences. Always include literal CJK
        # matches, even when another term already has English FTS matches.
        cjk = [term for term in terms if re.search(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]", term)]
        queries = []
        if cjk:
            clause = " OR ".join("instr(search.title || '\n' || search.body, ?) > 0" for _ in cjk)
            queries.append(("SELECT e.id, e.record FROM search JOIN evidence e ON e.id=search.rowid WHERE (" +
                            clause + ")" + kind_clause + " ORDER BY e.id", cjk + kind_args))
        queries.append(("SELECT e.id, e.record FROM search JOIN evidence e ON e.id=search.rowid "
                        "WHERE search MATCH ?" + kind_clause + " ORDER BY bm25(search)", [expression] + kind_args))
        if not cjk:
            clause = " OR ".join("instr(search.title || '\n' || search.body, ?) > 0" for _ in terms)
            queries.append(("SELECT e.id, e.record FROM search JOIN evidence e ON e.id=search.rowid WHERE (" +
                            clause + ")" + kind_clause + " ORDER BY e.id", terms + kind_args))
        for sql, arguments in queries:
            # Filter kind before ranking; stream until enough current results
            # exist. Stale passages or another kind must not hide valid facts.
            for identifier, encoded in connection.execute(sql, arguments):
                if identifier in seen:
                    continue
                seen.add(identifier)
                row = json.loads(encoded)
                key = row["path"], row["sha256"]
                if key not in checked:
                    try:
                        path = source_path(row["path"], Path.cwd())
                        checked[key] = fingerprint(path) == row["sha256"]
                    except (OSError, ValueError):
                        checked[key] = False
                    if not checked[key]:
                        omitted.append({"path": row["path"], "reason": "Source changed or is unavailable; rebuild the cache."})
                if not checked[key]:
                    continue
                row["retrieval_only"] = True
                row["acceptance"] = False
                row["source_current"] = True
                results.append(row)
                if len(results) >= limit:
                    break
            if len(results) >= limit:
                break
    return {"query": query, "results": results, "omitted_stale_sources": omitted,
            "acceptance": False, "note": "Recheck exact hypotheses, complete dependencies and original evidence before reuse."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    index = commands.add_parser("index", help="Rebuild a disposable cache from explicit sources/candidates.")
    index.add_argument("--database", required=True)
    index.add_argument("--sources", help="JSON manifest: documents with path, title and optional URL/locator/SHA256.")
    index.add_argument("--facts", action="append", default=[], help="Frozen Prover candidate JSON; repeat for multiple targets.")
    query = commands.add_parser("search", help="Retrieve current source passages or exact-context claims.")
    query.add_argument("--database", required=True)
    query.add_argument("query")
    query.add_argument("--kind", choices=["source", "fact"])
    query.add_argument("--limit", type=int, default=8)
    args = parser.parse_args()
    try:
        result = build(args.database, args.sources, args.facts) if args.command == "index" else search(args.database, args.query, args.kind, args.limit)
    except (ValueError, OSError, KeyError, TypeError, sqlite3.Error, subprocess.SubprocessError) as error:
        parser.exit(1, str(error) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
