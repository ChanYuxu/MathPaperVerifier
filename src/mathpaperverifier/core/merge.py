"""Deterministic three-way integration. Conflicts return to the branch author."""
from difflib import SequenceMatcher
from pathlib import Path

from .contracts import MergeConflict, digest, require
from .files import freeze_tree, inside, tree_manifest

CONFIG = {"lean-toolchain", "lakefile.toml", "lakefile.lean", "lake-manifest.json"}


def edits(base, other):
    return [(a, b, other[c:d]) for tag, a, b, c, d in SequenceMatcher(None, base, other, autojunk=False).get_opcodes()
            if tag != "equal"]


def merge_text(base, incoming, current, *, combine_insertions=False):
    if incoming == base or incoming == current:
        return current
    if current == base:
        return incoming
    original = base.splitlines(keepends=True)
    left, right = edits(original, current.splitlines(keepends=True)), edits(original, incoming.splitlines(keepends=True))
    combined = list(left)
    for change in right:
        a, b, replacement = change
        duplicate = False
        for start, end, existing in combined:
            if change == (start, end, existing):
                duplicate = True
                break
            overlap = max(a, start) < min(b, end)
            overlap |= a == b and start <= a < end or start == end and a <= start < b
            if a == b == start == end:
                # Imports and end-of-file additions can be combined, but their
                # compiled meanings must still pass the post-merge checks.
                safe = combine_insertions or a == len(original) or all(not line.strip() or line.lstrip().startswith("import ")
                                                   for line in existing + replacement)
                if safe:
                    existing.extend(replacement if combine_insertions or a == len(original) else [line for line in replacement if line not in existing])
                    duplicate = True
                    break
                overlap = True
            if overlap:
                raise MergeConflict("proof", "Overlapping source edits require a rebased, independently reviewed branch.")
        if not duplicate:
            combined.append(change)
    result, cursor = [], 0
    for start, end, replacement in sorted(combined, key=lambda row: (row[0], row[1])):
        require(start >= cursor, "Overlapping merge changes escaped conflict detection.")
        result.extend(original[cursor:start]); result.extend(replacement); cursor = end
    result.extend(original[cursor:])
    return "".join(result)


def merge_trees(base: Path | None, incoming: Path, current: Path | None, destination: Path):
    manifests = [tree_manifest(path) if path else {} for path in (base, incoming, current)]
    before, candidate, head = manifests
    destination.mkdir(parents=True, exist_ok=False)
    paths, changed = sorted(set(before) | set(candidate) | set(head)), []
    for name in paths:
        old, new, present = before.get(name), candidate.get(name), head.get(name)
        if old == new:
            chosen, root = present, current
        elif old == present or new == present:
            chosen, root = new, incoming
        else:
            if name in CONFIG or old is None or new is None or present is None:
                raise MergeConflict("proof", f"Conflicting file or project configuration: {name}")
            try:
                text = merge_text(inside(base, name).read_text(), inside(incoming, name).read_text(), inside(current, name).read_text(),
                                  combine_insertions=name.endswith(".lean"))
            except (UnicodeError, MergeConflict) as error:
                raise MergeConflict("proof", f"Cannot integrate {name}: {error}") from error
            target = inside(destination, name, exists=False)
            target.parent.mkdir(parents=True, exist_ok=True); target.write_text(text)
            chosen, root = None, None
        if chosen is not None:
            target = inside(destination, name, exists=False)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(inside(root, name).read_bytes())
        if old != new:
            changed.append(name)
    return {"schema": "mpv-merge/1", "base_sha256": digest(before), "incoming_sha256": digest(candidate),
            "head_sha256": digest(head), "merged_sha256": digest(tree_manifest(destination)), "changed_files": changed}
