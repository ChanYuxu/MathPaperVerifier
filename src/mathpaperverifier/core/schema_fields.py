"""Shared fields for versioned contracts. Do not import the schema registry here."""
from .evidence_dates import DAY_PATTERN, PUBLICATION_PATTERN


def obj(properties, required=None):
    return {"type": "object", "additionalProperties": False, "properties": properties,
            "required": list(properties) if required is None else required}


def arr(item):
    return {"type": "array", "items": item}


TEXT = {"type": "string", "minLength": 1}
SEARCH_DATE = {**TEXT, "pattern": DAY_PATTERN}
PUBLICATION_DATE = {**TEXT, "pattern": PUBLICATION_PATTERN}
STRINGS = arr(TEXT)
NULL_TEXT = {"type": ["string", "null"]}
SPAN = obj({"file": TEXT, "start_line": {"type": "integer", "minimum": 1},
            "end_line": {"type": "integer", "minimum": 1}, "excerpt": TEXT})
SPAN["properties"]["offsets"] = {"anyOf": [obj({"start": {"type": "integer", "minimum": 0}, "end": {"type": "integer", "minimum": 1}}), {"type": "null"}]}
PAIR = obj({"id": TEXT, "goal": TEXT, "proof": TEXT, "outcome": {"enum": ["proved", "refuted"]}})
DOCUMENT_PATH = {**TEXT, "pattern": "^(?!/)(?![A-Za-z][A-Za-z0-9+.-]*:)"}
DOCUMENT = obj({"file": DOCUMENT_PATH, "locator": TEXT, "excerpt": TEXT})
