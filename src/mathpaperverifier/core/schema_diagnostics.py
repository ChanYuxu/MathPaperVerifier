"""Bound failed submission feedback by field, never by paper size.

The validator has already rejected the submission. Ranking here is only
for presenting likely repairs when a schema admits several wire formats.
"""
from itertools import islice


def _closest(error):
    branches = {}
    for child in error.context:
        if child.schema_path:
            branches.setdefault(child.schema_path[0], []).append(child)
    if not branches:
        return []

    def score(index):
        # First distinguish delta/complete and the operation discriminator
        # of concrete edit records. Then prefer the most matching keys.
        spec = error.validator_value[index]
        spec = spec if isinstance(spec, dict) else {}
        props = spec.get("properties", {})
        values = error.instance if isinstance(error.instance, dict) else {}
        keys = values.keys() & props.keys()
        tagged = [k for k in keys if isinstance(props[k], dict) and "const" in props[k]]
        correct = sum(props[k]["const"] == values[k] for k in tagged)
        fields = len(values.keys() - props.keys()) + len(set(spec.get("required", [])) - values.keys())
        return (len(tagged) - correct, -correct, fields, -len(keys), len(branches[index]), index)
    return branches[min(branches, key=score)]


def _leaves(error):
    if error.validator in ("anyOf", "oneOf") and error.context:
        selected = _closest(error)
        if selected:
            for child in selected:
                yield from _leaves(child)
            return
    yield error


def _field(error):
    pointer = "/".join(str(k).replace("~", "~0").replace("/", "~1") for k in error.absolute_path)
    if len(pointer) > 180:
        pointer = pointer[:78] + "/…/" + pointer[-90:]
    message = error.message
    if len(message) > 280:
        if error.validator in ("enum", "type", "const", "pattern", "minItems", "maxItems", "minLength", "maxLength"):
            message = f"Expected {error.validator} {str(error.validator_value)[:210]}."
        else:
            message = message[:116] + " … " + message[-126:]
    return (pointer or "$") + ": " + message


def explain(errors):
    """Return compact paths. No object or alternative is accepted here."""
    alternative = any(e.validator in ("anyOf", "oneOf") and e.context for e in errors)
    first = list(islice((e for root in errors for e in _leaves(root)), 9))
    rows = list(dict.fromkeys(_field(e) for e in first[:8]))
    if len(first) > 8:
        rows.append("Additional invalid fields omitted. Validate the complete candidate again.")
    if alternative:
        rows.append("Showing the closest schema alternative. Check the full schema for other permitted forms.")
    return "\n".join(rows)
