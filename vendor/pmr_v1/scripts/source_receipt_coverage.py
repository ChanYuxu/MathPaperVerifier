#!/usr/bin/env python3
"""Read-only coverage of returned line anchors in saved source receipts.

This checks text presence, not reading, authenticity, access status, mathematical
correctness or literature coverage. No Store, network or acceptance operation
is performed. Input files are never modified; JSON is written only to stdout.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re


ANCHOR = re.compile(r"^L(\d+)(?:@P\d+(?:-\d+)?)?:")
SOURCE_HEADER = re.compile(r"^.*\((https?://\S+)\)\s*$")
TEXT_FIELDS = ("content", "text", "output", "result")


def line_region(value):
    """Parse an inclusive source-line range."""
    try:
        first, last = (int(part) for part in value.split(":"))
        if first < 0 or last < first:
            raise ValueError
        return first, last
    except ValueError:
        raise argparse.ArgumentTypeError("Use FIRST:LAST with 0 <= FIRST <= LAST.") from None


def regions(numbers):
    """Compact a set of line numbers without filling gaps."""
    result = []
    for number in sorted(numbers):
        if result and number == result[-1]["last"] + 1:
            result[-1]["last"] = number
        else:
            result.append({"first": number, "last": number})
    return result


def text_payloads(value, diagnostics, depth=0):
    """Decode JSON strings and supported returned-text envelopes, not requests."""
    if depth > 30:
        raise ValueError("Receipt nesting exceeds the supported depth.")
    if isinstance(value, str):
        if value.lstrip().startswith(('"', "{", "[")):
            try:
                decoded = json.loads(value)
            except json.JSONDecodeError:
                pass
            else:
                return text_payloads(decoded, diagnostics, depth + 1)
        return [value]
    if isinstance(value, list):
        return [text for item in value for text in text_payloads(item, diagnostics, depth + 1)]
    if isinstance(value, dict):
        if value.get("type") in ("image", "audio", "resource_link"):
            return []
        fields = [key for key in TEXT_FIELDS if key in value]
        if fields:
            return [text for key in fields
                    for text in text_payloads(value[key], diagnostics, depth + 1)]
    diagnostics.append("Unsupported JSON payload; no text was inferred from request/metadata fields.")
    return []


def inspect_receipt(path, source_url):
    raw = path.read_bytes()
    body = raw.decode("utf-8-sig")
    try:
        document = json.loads(body)
    except json.JSONDecodeError as error:
        if path.suffix.lower() == ".json":
            raise ValueError(f"Invalid JSON receipt: {path}: {error.msg}") from error
        document, payload_format = body, "plain_text"
    else:
        payload_format = "json_" + type(document).__name__
    diagnostics = []
    payloads = text_payloads(document, diagnostics)
    observed, source_urls = set(), set()
    unassigned, ignored, selected_blocks = 0, 0, 0
    for payload in payloads:
        current_source = None
        for line in payload.splitlines():
            anchor = ANCHOR.match(line)
            if anchor:
                if current_source == source_url:
                    observed.add(int(anchor.group(1)))
                elif current_source is None:
                    unassigned += 1
                else:
                    ignored += 1
                continue
            header = SOURCE_HEADER.match(line)
            if header:
                current_source = header.group(1)
                source_urls.add(current_source)
                selected_blocks += current_source == source_url
    if not selected_blocks:
        diagnostics.append("No source header matched the selected URL; unassigned anchors were excluded.")
    if selected_blocks and not observed:
        diagnostics.append("Selected source blocks contained no returned line anchors.")
    return observed, {
        "path": str(path), "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
        "payload_format": payload_format, "text_payload_count": len(payloads),
        "source_urls": sorted(source_urls), "selected_source_blocks": selected_blocks,
        "selected_unique_line_count": len(observed), "returned_regions": regions(observed),
        "unassigned_anchor_count": unassigned, "ignored_other_source_anchor_count": ignored,
        "diagnostics": diagnostics,
    }


def receipt_coverage(paths, source_url, requested_regions):
    expected = {number for first, last in requested_regions for number in range(first, last + 1)}
    if not expected:
        raise ValueError("At least one source-line region is required.")
    observed, files = set(), []
    for path in dict.fromkeys(Path(path).resolve() for path in paths):
        found, record = inspect_receipt(path, source_url)
        observed.update(found)
        files.append(record)
    missing = expected - observed
    return {
        "schema_version": "pmr-source-receipt-coverage/1", "read_only": True, "acceptance": False,
        "scope": "Returned line-anchor presence only; no reading, authenticity, access, mathematical or novelty verdict.",
        "source_url": source_url, "requested_regions": regions(expected),
        "expected_line_count": len(expected), "covered_line_count": len(expected & observed),
        "missing_line_count": len(missing), "missing_regions": regions(missing),
        "complete_anchor_coverage": not missing, "returned_regions": regions(observed),
        "files": files,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-url", required=True, help="Exact URL in returned source headers; no identity is inferred.")
    parser.add_argument("--lines", type=line_region, action="append", required=True,
                        help="Inclusive FIRST:LAST region; repeat for disjoint regions.")
    parser.add_argument("receipts", nargs="+", type=Path,
                        help="Raw text, JSON string, or content/text/output/result JSON envelopes.")
    args = parser.parse_args(argv)
    try:
        report = receipt_coverage(args.receipts, args.source_url, args.lines)
    except (OSError, UnicodeError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["complete_anchor_coverage"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
