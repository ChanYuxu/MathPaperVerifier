"""Compact source pointers for candidates, expanded against the frozen edition."""
from copy import deepcopy

from .contracts import require
from .files import inside


def schema(value, *, targets=None, compact_references=False):
    from .manuscript import REFERENCE
    from .schemas import SPAN, TEXT, obj

    if compact_references and value is REFERENCE:
        generated = ("source", "command", "target")
        fields = {key: child for key, child in REFERENCE["properties"].items() if key not in generated}
        fields["occurrence"] = TEXT
        required = [key for key in REFERENCE["required"] if key not in generated] + ["occurrence"]
        return {"anyOf": [obj(fields, required=required), schema(value)]}
    if value is SPAN:
        location = obj({
            "file": {"type": "integer", "minimum": 1},
            "lines": {"type": "array", "minItems": 2, "maxItems": 2,
                      "items": {"type": "integer", "minimum": 1}},
            "quote": TEXT,
        }, required=["file", "lines"])
        return {"anyOf": [SPAN, location]}
    if isinstance(value, dict):
        result = {key: schema(item, compact_references=compact_references) for key, item in value.items()}
        props = result.get("properties", {})
        if {"clauses", "required_checks", "statement_dependencies"} <= props.keys():
            # A compact form for an explicitly scoped local statement. Never
            # infer which of the owner's dependencies this part really uses.
            props["clauses"]["items"]["properties"]["allowed_dependencies"] = deepcopy(props["statement_dependencies"])
        if targets is not None and "scope_resolution" in result.get("properties", {}):
            if not targets:
                # The canonical empty list follows from the request, with no
                # mathematical choice for an author or reviewer to make.
                result["properties"].pop("scope_resolution")
                result["required"].remove("scope_resolution")
            else:
                choices = result["properties"]["scope_resolution"]
                choices.update(minItems=len(targets), maxItems=len(targets))
                choices["items"]["properties"]["request"] = {"enum": sorted(set(targets))}
        return result
    if isinstance(value, list):
        return [schema(item, compact_references=compact_references) for item in value]
    return value


def prepare(source, frozen_names, work, references=()):
    index = SourcePointers(source, (), references)
    files = []
    for name in sorted(frozen_names):
        if not name.endswith((".tex", ".txt", ".bib", ".sty", ".cls", ".md")):
            continue
        try:
            lines = index.lines(name)
        except UnicodeDecodeError:
            continue  # The original bytes remain available from intake.
        number = len(files) + 1
        path = work / "source-index" / (str(number) + ".txt")
        path.parent.mkdir(exist_ok=True)
        path.write_text("\n".join(f"{i:5} {line}" for i, line in enumerate(lines, 1)), encoding="utf-8")
        files.append({"file": number, "source": name, "numbered_text": path.relative_to(work).as_posix()})
    index.files = tuple(entry["source"] for entry in files)
    return index, files


def decode(payload, contract, pointers, targets):
    from .schemas import validate

    validate(payload, contract)
    canonical = pointers.expand(payload)
    if not targets:
        canonical["scope_resolution"] = []
    return canonical


class SourcePointers:
    def __init__(self, source, files, references=()):
        self.source = source
        self.files = tuple(files)
        self.text = {}
        self.references = {row["id"]: row for row in references}

    def lines(self, name):
        if name not in self.text:
            self.text[name] = inside(self.source, name).read_text(encoding="utf-8").splitlines()
        return self.text[name]

    def expand(self, value):
        if isinstance(value, list):
            return [self.expand(item) for item in value]
        if not isinstance(value, dict):
            return value
        if "occurrence" in value:
            ref = self.references.get(value["occurrence"])
            require(ref is not None, "Use an exact reference occurrence ID from the frozen source index.")
            return {**{key: item for key, item in value.items() if key != "occurrence"},
                    **{key: deepcopy(ref[key]) for key in ("source", "command", "target")}}
        if not isinstance(value.get("file"), int) or "lines" not in value:
            row = {key: self.expand(item) for key, item in value.items()}
            if {"id", "clauses", "required_checks", "statement_dependencies"} <= row.keys():
                existing = {item["id"] for item in row["required_checks"]}
                for clause in row["clauses"]:
                    if "allowed_dependencies" not in clause:
                        continue
                    allowed = clause.pop("allowed_dependencies")
                    name = f"clause:{row['id']}/{clause['id']}"
                    require(clause["check"] is None and name not in existing,
                            "Supply either one explicitly linked clause check or an inline dependency list.")
                    require(len(set(allowed)) == len(allowed) and row["id"] not in allowed,
                            "A clause cannot depend on itself or duplicate a dependency.")
                    existing.add(name)
                    clause["check"] = name
                    row["required_checks"].append({"id": name, "kind": "statement_clause", "source": deepcopy(clause["source"]),
                                                   "claim": clause["claim"], "step": None, "allowed_dependencies": allowed})
            return row
        number = value["file"]
        require(1 <= number <= len(self.files), "Source pointer names an unknown frozen file number.")
        name = self.files[number - 1]
        start, end = value["lines"]
        lines = self.lines(name)
        require(1 <= start <= end <= len(lines), f"Source pointer outside {name}: {start}–{end}.")
        chunk = "\n".join(lines[start - 1:end])
        excerpt = value.get("quote", chunk)
        position = chunk.find(excerpt)
        require(excerpt.strip() and position >= 0 and chunk.find(excerpt, position + 1) < 0,
                f"Use one exact nonempty source quote within {name}: {start}–{end}.")
        return {"file": name, "start_line": start, "end_line": end, "excerpt": excerpt,
                "offsets": {"start": position, "end": position + len(excerpt)}}
