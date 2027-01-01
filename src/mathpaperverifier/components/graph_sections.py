"""Conservatively isolate a returned section during independent graph review."""
import re

from ..core.contracts import ContractError, require
from .graph_evidence import SOURCE_FIELDS


def _extra_enclosure(span):
    """Only a self-contained, non-nested front or back matter environment."""
    raw = span["excerpt"].strip()
    text = re.sub(r"(?m)(?<!\\)((?:\\\\)*)%[^\n]*",r"\1",raw)
    opening = re.match(r"\\begin\{(abstract|thebibliography)\}",text)
    if not opening or re.search(r"\\(?:(?:sub){0,2}section|input|include|verb|subfile)\b",text):
        return None
    kind = opening[1]
    if (not text.endswith(r"\end{" + kind + "}") or
            re.findall(r"\\(begin|end)\s*\{(?:abstract|thebibliography)\}",text) != ["begin","end"]):
        return None
    return kind


def _level(span):
    raw = span["excerpt"].lstrip()
    if raw.startswith(r"\begin{document}"):
        return 0
    heading = re.match(r"\\((?:sub){0,2}section)\*?\s*[\[{]", raw)
    return None if not heading else 1 + heading[1].count("sub")


def _intervals(evidence, complaints, *, precise=False):
    """Require independent and registry headings on the same unambiguous TeX lines."""
    # In a single-file article the registry often opens at the title or
    # document, while the independent census starts at the abstract delimiter.
    # Do not equate their contents. Quarantine the entire front matter and
    # every dependent reading, and still require *all* body headings to match.
    registry = evidence.inventory["sections"]
    census = evidence.census["sections"]
    first = registry[0]["source"]
    abstract = census[0]["source"]
    front = (abstract["excerpt"].strip() == r"\begin{abstract}"
             and re.match(r"\\(?:begin\{(?:document|frontmatter)\}|title\s*\{)",first["excerpt"].strip())
             and first["file"] == abstract["file"]
             and first["start_line"] <= abstract["start_line"])
    if front:
        evidence.exact_passage(first)
    headings = {}
    for row in evidence.inventory["sections"]:
        span = row["source"]
        rank = _level(span)
        if front and row is registry[0]:
            continue
        if rank is None:
            continue
        file, start, _ = evidence.exact_passage(span)
        require(rank or not headings, "Unexpected or repeated document start.")
        require((file, span["start_line"]) not in headings, "Ambiguous section heading.")
        headings[file, span["start_line"]] = (start, rank)
    sections, extra = {}, {}
    seen = set()
    prior_line = 0
    for row in evidence.census["sections"]:
        span = row["source"]
        file, start, _ = evidence.exact_passage(span)
        line = span["start_line"]
        require(file.endswith(".tex") and row["id"] not in seen and prior_line < line,
                "Ambiguous independent section order.")
        seen.add(row["id"])
        # A census can quote an entire section, including its children.
        # Compare exact starts first, then bound every enclosure by heading depth.
        prior_line = line
        if front and row is census[0]:
            first_file, start_body = next(iter(headings), ("",0))
            require(first_file == file and span["end_line"] < start_body
                    and first["end_line"] < start_body, "Ambiguous front matter.")
            extra["abstract"] = (file, 1, start_body)
            sections[row["id"]] = (file,1)
            continue
        if (re.fullmatch(r"\\begin\{thebibliography\}\{[^{}]+\}", span["excerpt"].strip())
                and row is census[-1] and registry[-1]["source"] == span):
            # A shared opening delimiter never certifies the bibliography.
            # Include the entire tail up to EOF, even after the environment.
            extra["thebibliography"] = (file, line, float("inf"))
            sections[row["id"]] = (file,line)
            continue
        if kind := _extra_enclosure(span):
            require(kind not in extra and row["id"] not in complaints,
                    "An ambiguous or contested extra environment needs full review.")
            extra[kind] = (file,line,span["end_line"]+1)
            continue
        require(headings.get((file,line)) == (start, _level(span)), "Unaligned section boundary.")
        sections[row["id"]] = (file,line)
    # Only peripheral unmatched delimiters may differ. Never omit any
    # evidence from the leading or trailing intervals, even without a gap.
    if sections and headings:
        first_key, last_key = next(iter(headings)), next(reversed(headings))
        if (first_key not in sections.values() and headings[first_key][1] == 0
                and first["excerpt"].strip() == r"\begin{document}" and len(headings) > 1):
            headings.pop(first_key)
            file, start_body = next(iter(headings))
            # A separately quoted *closed* abstract may be strictly inside
            # the registry's preamble. Quarantine the union, never collapse
            # two mathematical sections or a contested enclosure.
            separate = ("abstract" in extra and _extra_enclosure(abstract) == "abstract"
                        and census[0]["id"] not in complaints and abstract["file"] == file
                        and first["end_line"] < abstract["start_line"] <= abstract["end_line"] < start_body
                        and extra["abstract"] == (file, abstract["start_line"], abstract["end_line"] + 1))
            require(file == first_key[0] and first["end_line"] < start_body
                    and ("abstract" not in extra or separate), "Ambiguous registry opening.")
            extra["abstract"] = (file, 1, start_body)
        tail = registry[-1]["source"]
        if (last_key not in sections.values() and last_key == (tail["file"],tail["start_line"])
                and re.match(r"\\section\*\s*[{[]", tail["excerpt"].lstrip())):
            headings.pop(last_key)
            extra["tail"] = (*last_key, float("inf"))
    body = [value for value in sections.values() if value in headings]
    require(body and len(body) == len(headings) and body == list(headings) == sorted(headings)
            and len({file for file,_ in headings}) == 1, "The census and registry need identical section boundaries.")
    # The blind census may list the abstract and bibliography separately.
    # Compare every section heading as before. Reopen all extra enclosures,
    # even those without an objection, along with any evidence touching them.
    for kind,(file,line,end) in extra.items():
        require(all(f == file and (end <= i if kind == "abstract" else line > i) for f,i in headings),
                "An extra environment is interleaved with mathematical sections.")
    stops = {}
    for row in evidence.census["sections"]:
        if row["id"] not in sections:
            continue
        file, first = sections[row["id"]]
        if (file,first) not in headings:
            stops[row["id"]] = next(end for f,line,end in extra.values() if (file,first)==(f,line))
            continue
        _, level = headings[file, first]
        end = min((line for (_, line), (_, depth) in headings.items()
                   if line > first and (not level or depth <= level)), default=float("inf"))
        for kind in ("thebibliography","tail"):
            if kind in extra:
                end = min(end, extra[kind][1])
        require(row["source"]["end_line"] < end, "Independent section spans a peer or parent.")
        stops[row["id"]] = end
    ranges = list(extra.values())
    for sid, findings in complaints.items():
        file, first = sections[sid]
        end = stops[sid]
        # An ordinary reuse plan requires a source-bound objection from
        # the same reader. A pooled second lookup is for navigation only,
        # with every judgment reopened by the caller.
        require(findings and all(x.get("source") and x.get("node") in evidence.nodes for x in findings),
                "Unlocated objection to section coverage.")
        located = False
        for finding in findings:
            span = finding["source"]
            evidence.exact_passage(span)
            if (span["file"] == file and first <= span["start_line"] <= span["end_line"] < end
                    and _touches(evidence, evidence.nodes[finding["node"]], [(file,first,end)])):
                located = True
                if precise:
                    ranges.append((file,span["start_line"],span["end_line"]+1))
        require(located, "No matching objection in this section.")
        if not precise:
            ranges.append((file,first,end))
    return sorted(ranges)


def _touches(evidence, value, intervals, *, local=False):
    if isinstance(value, dict):
        if SOURCE_FIELDS <= value.keys():
            evidence.exact_passage(value)
            return any(value["file"] != file or
                       (value["start_line"] < end and first <= value["end_line"])
                       for file,first,end in intervals)
        # All headings appear in every item's global scope metadata. The
        # normal binding still compares this scope byte for byte. Global
        # and section coverage are always reassigned.
        context = {"statements","scope","contributions","materials","problems"} <= value.keys()
        if local and context:
            return False
        return any(_touches(evidence,v,intervals,local=local) for k,v in value.items() if not (context and k == "scope"))
    if isinstance(value,(list,tuple)):
        return any(_touches(evidence,v,intervals,local=local) for v in value)
    return False


def reopen_sections(old, new, complaints, keys, owners, new_owners, matches, *, precise=False, direct_only=False, objections=()):
    """Return extra mandatory readings, or None when no safe boundary exists."""
    try:
        if (old.view is None or new.view is None or old.edition["intake"] != new.edition["intake"]
                or old.inventory["sections"] != new.inventory["sections"]
                or old.census["sections"] != new.census["sections"]):
            return None
        intervals = _intervals(old, complaints, precise=precise)
        if not intervals or intervals != _intervals(new, complaints, precise=precise):
            return None
        # Keep the complete front/tail quarantine, including indirect support.
        # Within a contested section, distinguish a direct collision from
        # unchanged upstream context needing a separate impact decision.
        if precise:
            for finding in objections:
                span = finding.get("source")
                if not span or old.exact_passage(span) != new.exact_passage(span):
                    return None
                intervals.append((span["file"],span["start_line"],span["end_line"]+1))
        peripheral = _intervals(old,{}) if precise else []
        reopen = {("task_scope","coverage")}
        for evidence, table in ((old,owners),(new,new_owners)):
            touched = {nid for nid,node in evidence.nodes.items() if _touches(evidence,node,intervals)}
            for key in keys - reopen:
                item, aspect = key
                if item.startswith("census-section:") or table.get(key) in touched:
                    reopen.add(key)
                    continue
                match = matches.get(item[7:]) if aspect == "coverage" and item.startswith("census:") else None
                value = evidence.evidence_for(key,match)
                if (not value or _touches(evidence,value,intervals,local=direct_only)
                        or peripheral and _touches(evidence,value,peripheral)):
                    reopen.add(key)
        return reopen
    except (ContractError, OSError, KeyError, TypeError, IndexError):
        return None
