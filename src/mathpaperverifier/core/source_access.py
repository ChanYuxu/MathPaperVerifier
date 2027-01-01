"""Select one documented edition. Access limits never establish a theorem."""
import re

from .contracts import require
from .files import file_binding, inside
from .schema_fields import TEXT, obj

ACCESS = obj({
    "published": {"enum": ["available", "unavailable", "not_published"]},
    "preprint": {"enum": ["available", "unavailable", "not_consulted"]},
    "selected": {"enum": ["published", "preprint", "unavailable"]},
    "note": TEXT,
})


def selected_edition(access):
    if access["published"] == "available":
        return "published"
    require(access["preprint"] != "not_consulted", "Check the preprint before recording a missing source.")
    return "preprint" if access["preprint"] == "available" else "unavailable"


def check_source(row, root):
    """Legacy records retain their existing gates. No receipt means no exception."""
    name = row.get("source_file")
    access = row.get("edition_access")
    require(not (name or "").endswith(".access.txt") or access_limit(row),
            "A retrieval log cannot verify a source.")
    if not access:
        return
    require(name, "A selected edition or an access record needs a file.")
    path = inside(root, name)
    edition = selected_edition(access)
    require(edition == access["selected"] and access["note"].strip()
            and (row.get("source_locator") or "").strip() and (row.get("reason") or "").strip(),
            "Record the preferred accessible edition, its location and the access decision.")
    require(path.is_file() and path.stat().st_size, "Missing source or access record.")
    missing = edition == "unavailable"
    require((row["source_status"] == "unavailable") == missing,
            "The edition and documentary status disagree.")
    if missing:
        require(name.startswith("citation-sources/") and name.endswith(".access.txt")
                and path.read_text(encoding="utf-8").strip() == access["note"].strip(),
                "Save the actual retrieval attempts and limitations in a separate .access.txt file.")


def work_key(use):
    return (use.get("bibliographic_source") or "").strip() or use.get("external")


def check_choices(rows, originals=(), *, root=None):
    """Bind each new edition to the same bytes across all its locators."""
    works = {u["id"]: work_key(u) for u in originals}
    choices, files = {}, {}
    for row in rows:
        access = row.get("edition_access")
        key = row.get("external", row.get("id"))
        if access:
            require(access["selected"] == selected_edition(access), "Invalid edition preference.")
            choice = access["selected"]
            if root is not None and choice != "unavailable":
                name = row.get("source_file")
                if name not in files:
                    files[name] = file_binding(inside(root, name))["sha256"]
                choice = (choice, files[name])
        else:
            choice = None
        for family in (("result", key), ("work", works.get(row["id"]))):
            if family[1]:
                require(choices.setdefault(family, choice) == choice,
                        "Inconsistent edition choices for the same external result or work.")


def access_limit(row):
    return (row.get("source_status") == "unavailable"
            and (row.get("edition_access") or {}).get("selected") == "unavailable")


_ABSTRACT = re.compile(r"(?:\bmessage\.abstract\b|\babstract[- ]only\b|\bpublisher[- ]deposited abstract\b|"
                       r"\babstract\s+(?:in|on|at)\s+(?:crossref|arxiv)|(?:仅|只)(?:核对|有|依据)?摘要|"
                       r"^(?:abstract|摘要)(?:$|[:,，：]))", re.I)
_METADATA = re.compile(r"(?:\b(?:metadata|bibliographic record|catalog(?:ue)? entry|crossref record)\b|"
                       r"仅书目信息|仅元数据)", re.I)
TEXT_MATERIALS = {"pdf", "document"}


def source_material(row, root, cache):
    """Classify the archived bytes once per file, then restrict by occurrence."""
    name = row.get("source_file")
    if access_limit(row) or (name or "").endswith(".access.txt"):
        return "access_log"
    if not root or not name:
        return "missing"
    if name not in cache:
        path = inside(root, name, exists=False)
        if not path.is_file() or not path.stat().st_size:
            return "missing"
        with path.open("rb") as stream:
            header = stream.read(1024).lstrip()
        cache[name] = ("pdf" if header.startswith(b"%PDF-") else
                       "record" if path.suffix.lower() in {".bib", ".ris", ".json"} or
                       header.startswith((b'{"message"', b'{"status"')) else "document")
    locator = (row.get("source_locator") or "").strip()
    if _ABSTRACT.search(locator):
        return "abstract"
    if _METADATA.search(locator):
        return "record"
    return cache[name]


CITATION_ASPECTS = ("citation", "citation_source", "citation_premises", "citation_consequence")


def citation_review_issues(originals, uses, checks, *, assigned=None):
    """A missing text excuses just its source reading, never an operative use."""
    submitted = {r["id"]: r for r in uses}
    judgments = {(r["item"], r["aspect"]): r for r in checks}
    for use in originals:
        key = use["id"]
        for aspect in CITATION_ASPECTS:
            if assigned is not None and (key, aspect) not in assigned:
                continue
            row = judgments.get((key, aspect), {})
            decision = row.get("decision")
            if aspect == "citation_source" and access_limit(submitted.get(key, {})):
                if decision != "not_applicable" or not row.get("reason", "").strip():
                    yield key, "citation_access", "Record the unavailable text independently and explain the access limit."
                continue
            optional = use["role"] == "background" and aspect in {"citation_premises", "citation_consequence"}
            if (not decision or decision == "unresolved" or not row.get("reason", "").strip()
                    or aspect == "citation_source" and decision == "minor_completion"
                    or decision == "not_applicable" and not optional):
                yield key, aspect, "Missing explicit independent judgment for " + aspect + "."


def access_notices(rows, materials):
    for_use = []
    for row in rows:
        access = row.get("edition_access") or {}
        kind = materials[row["id"]]
        if kind in TEXT_MATERIALS and access.get("selected") != "preprint":
            continue
        for_use.append({"item": row["id"], "external": row["external"], "material": kind,
                        "edition": access.get("selected"), "note": access.get("note") or row["reason"],
                        "locator": row["source_locator"], "record": row["source_file"]})
    return for_use
