"""Cycle-safe dependency traversal. The caller selects the edges and boundary."""

SOURCE_EDGES = ("statement_dependencies", "proof_dependencies", "context_dependencies")


def walk(roots, children):
    """Yield each key once in stack order, before following its outgoing edges."""
    pending, seen = list(roots), set()
    while pending:
        key = pending.pop()
        if key not in seen:
            seen.add(key)
            yield key
            pending.extend(children(key))


def reachable(roots, children):
    """Include the roots. Materialize only the set when order is irrelevant."""
    seen = set(roots)
    pending = list(seen)
    while pending:
        for key in children(pending.pop()):
            if key not in seen:
                seen.add(key)
                pending.append(key)
    return seen


def source_parents(row):
    for field in SOURCE_EDGES:
        yield from row[field]
