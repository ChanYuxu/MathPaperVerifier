"""Resolve only exact, uniquely occurring source excerpts; never guess meaning."""
from .contracts import ContractError, digest
from .files import inside


def unique_position(text, excerpt):
    position = text.find(excerpt)
    if position < 0 or text.find(excerpt, position + 1) >= 0:
        return None
    return position


def normalize_findings(findings, root):
    """Bind only reviewer quotations. Never rewrite suggested edits or verdicts.

    A finding can narrow the work assigned on the next pass. Do not move it
    to another section, trim its text or silently choose among occurrences.
    """
    from .policy import source_offsets
    changes = []
    files = {}
    for i, finding in enumerate(findings):
        span = finding.get("source")
        if not span or not span.get("offsets") or not span["excerpt"].strip():
            continue
        name = span["file"]
        if name not in files:
            files[name] = inside(root, name).read_text(encoding="utf-8").splitlines()
        lines = files[name]
        try:
            source_offsets(span, lines)
            continue
        except ContractError:
            pass
        start, end = span["start_line"], span["end_line"]
        if not 1 <= start <= end <= len(lines):
            continue
        pos = unique_position("\n".join(lines[start-1:end]), span["excerpt"])
        if pos is None:
            continue
        corrected = {**span, "offsets": {"start": pos, "end": pos + len(span["excerpt"])}}
        source_offsets(corrected, lines)
        changes.append(dict(field=f"/findings/{i}/source", finding=finding["id"],
                            before=span["offsets"], after=corrected["offsets"],
                            excerpt_sha256=digest(span["excerpt"]), method="exact-unique-in-range"))
        finding["source"] = corrected
    return changes


def corrected_span(span, text):
    excerpt = span["excerpt"]
    if not excerpt.strip():
        return None
    start, end = span["start_line"], span["end_line"]
    lines = text.splitlines()
    if 1 <= start <= end <= len(lines):
        selected = "\n".join(lines[start - 1:end])
        position = unique_position(selected, excerpt)
        if position is not None:
            return {**span, "offsets": {"start": position, "end": position + len(excerpt)}}

        # A whole-line quotation may include the exact terminating newline.
        # The locator convention indexes the joined lines, without that delimiter.
        if excerpt.endswith("\n") and text.splitlines(keepends=True)[end - 1].endswith("\n"):
            position = unique_position(selected + "\n", excerpt)
            if position is not None and position + len(excerpt) == len(selected) + 1:
                return {**span, "excerpt": excerpt[:-1], "offsets": {"start": position, "end": len(selected)}}

    absolute = unique_position(text, excerpt)
    if absolute is None:
        return None
    if excerpt.endswith("\n"):
        excerpt = excerpt[:-1]
    start = text.count("\n", 0, absolute) + 1
    position = absolute - (text.rfind("\n", 0, absolute) + 1)
    return {**span, "start_line": start, "end_line": start + excerpt.count("\n"), "excerpt": excerpt,
            "offsets": {"start": position, "end": position + len(excerpt)}}


def normalize(value, root, path=""):
    from .policy import source_span
    changes = []
    if isinstance(value, list):
        for index, item in enumerate(value):
            changes += normalize(item, root, path + "/" + str(index))
    elif isinstance(value, dict):
        if {"file", "start_line", "end_line", "excerpt"} <= value.keys():
            try:
                source_span(value, root)
                return []
            except ContractError:
                pass
            # Exact text is authoritative. A repeated excerpt, absent file or
            # non-text source needs an Agent to supply unambiguous evidence.
            source = inside(root, value["file"], exists=False)
            if not source.is_file():
                return []
            try:
                text = source.read_text(encoding="utf-8")
            except UnicodeError:
                return []
            proposal = corrected_span(value, text)
            if proposal is None:
                return []
            try:
                source_span(proposal, root)
            except ContractError:
                return []
            before = {key: value.get(key) for key in ("start_line", "end_line", "offsets")}
            original = value["excerpt"]
            value.update(proposal)
            changes.append({"field": path, "before": before,
                            "after": {key: value[key] for key in before},
                            "excerpt_sha256": digest(value["excerpt"]), "submitted_excerpt_sha256": digest(original),
                            "method": "exact-unique-excerpt"})
        else:
            for key, item in value.items():
                changes += normalize(item, root, path + "/" + key)
    return changes
