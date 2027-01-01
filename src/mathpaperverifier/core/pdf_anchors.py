"""Locate exact TeX boundaries in frozen PDF page text."""
import re
import unicodedata

from .contracts import ContractError
from .files import inside, file_sha256
from .source import span_binding


_WORD = re.compile(r"[^\W_]+")
_PRINTED = {"definition": "definition", "defn": "definition", "lemma": "lemma", "lem": "lemma",
            "theorem": "theorem", "thm": "theorem", "proposition": "proposition", "prop": "proposition",
            "corollary": "corollary", "cor": "corollary", "claim": "claim"}
_OPEN = re.compile(r"^\\begin\s*\{([\w*]+)\}(?:\[([^\]\n]*)\])?")
_CLOSE = re.compile(r"\\end\s*\{([\w*]+)\}\s*$")
_LABEL = re.compile(r"\\label\s*\{([^{}\n]+)\}")
_PAGE_FILE = re.compile(r"^(.*\.pdf)\.pages/(\d+)\.txt$")
_LEX = re.compile(
    r"(?P<display>\\\[.*?\\\]|\$\$.*?\$\$)|"
    r"(?P<math>\\\(.*?\\\)|(?<!\\)\$(?!\$)(?:\\.|[^$\\])*?(?<!\\)\$)|"
    r"(?P<ref>\\(?:eqref|ref)\s*\{[^{}]+\})|"
    r"(?P<command>\\[a-zA-Z@]+(?:\{[^{}\n]*\})?|\\.|(?<!\\)\$)", re.S)
_GREEK = {"alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε",
          "lambda": "λ", "theta": "θ", "mu": "μ", "pi": "π", "sigma": "σ", "phi": "φ",
          "omega": "ω", "in": " ", "cong": " ", "neq": " ", "le": " ", "ge": " ", "mapsto": " "}
_PLAIN_ALGEBRA = re.compile(r"[A-Za-z0-9\s_+*=(),.\[\]/^\-]+")
_MATH_SPACING = re.compile(r"\\(?:qquad\b|quad\b|[ ,!;:])")
_SCRIPTS = re.compile(r"[_^](?:\{([A-Za-z0-9]+)\}|([A-Za-z0-9]))")
_EQUATION = re.compile(r"\\begin\s*\{equation\}.*?\\end\s*\{equation\}", re.S)
_MARGIN_TAG = re.compile(r"(?m)^(?P<display>.*?\S)[ \t]{5,}(?P<tag>\((?P<number>(?:[A-Z]\.)?\d+(?:\.\d+)*)\))[ \t]*$")
_DETACHED_TAG = re.compile(r"(?m)^[ \t]{12,}(?P<tag>\((?P<number>(?:[A-Z]\.)?\d+(?:\.\d+)*)\))[ \t]*$")


def tag_number(number):
    if isinstance(number, str) and re.fullmatch(r"\((?:[A-Z]\.)?\d+(?:\.\d+)*\)", number):
        return number[1:-1]
    return number


def display_tags(page):
    """Include a standalone right-margin tag adjacent to an indented equation."""
    for match in _MARGIN_TAG.finditer(page):
        if re.search(r"[=∼≅≤≥⊂∈→↦]", match["display"]):
            yield match
    for match in _DETACHED_TAG.finditer(page):
        previous = page[:match.start()].splitlines()
        following = page[match.end():].splitlines()
        before = previous[-1] if previous else ""
        after = following[1] if len(following) > 1 else ""
        # Some extractors put the two halves of tall delimiters on the
        # following line as a single non-printable glyph.
        if before.strip() in {"\x00", "\x01"} and len(previous) > 1:
            before = previous[-2]
        def adjacent(line):
            return (re.match(r"^[ \t]{5,}\S", line) and re.search(r"[=∼≅≤≥⊂∈→↦]", line)
                    and not _MARGIN_TAG.match(line))
        if adjacent(before) and (adjacent(after) or before.strip().endswith((".", ","))):
            yield match


def words(value):
    return _WORD.findall(unicodedata.normalize("NFKC", value).casefold())


def visible_text(value):
    value = re.sub(r"(?<!\\)%[^\n]*", "", value)
    value = _LABEL.sub("", value)
    return re.sub(r"\\(?:textit|textbf|emph|textnormal|mathrm|mathit|mathbf)\s*\{([^{}\n]+)\}", r"\1", value)


def math_words(fragment):
    math = fragment[2:-2] if fragment.startswith(r"\(") else fragment[1:-1]
    math = re.sub(r"\\([A-Za-z]+)", lambda match: _GREEK.get(match[1], match[0]), math)
    if "\\" in math:
        return None
    found = words(math)
    # Poppler can omit or insert spaces between adjacent identifiers.
    return [r" *".join(map(re.escape, term)) if term.isalpha() and len(term) <= 4 else re.escape(term)
            for term in found]


def anchor_pattern(fragment):
    """Require distinctive prose and visible tokens at both ends of an anchor."""
    parts = []
    prose = []
    start = 0
    for match in _LEX.finditer(fragment):
        plain = words(fragment[start:match.start()])
        parts.extend(map(re.escape, plain))
        prose.extend(plain)
        if match.lastgroup == "ref":
            parts.append(r"\d+(?: +\d+){0,3}")
        elif match.lastgroup == "math" and (literal := math_words(match[0])):
            parts.extend(literal)
        else:
            parts.append(None)
        start = match.end()
    plain = words(fragment[start:])
    parts.extend(map(re.escape, plain))
    prose.extend(plain)
    if (len(prose) < 5 or sum(len(word) >= 4 for word in prose) < 2
            or parts[0] is None or parts[-1] is None or parts.count(None) > 2):
        return None
    pattern = parts[0]
    for part in parts[1:]:
        if part is None:
            pattern += r"(?: +[^\W_]+){0,12}"
        else:
            pattern += " +" + part
    return re.compile(r"(?=((?<!\w)" + pattern + r"(?!\w)))")


def anchor_fragments(span, node, part):
    """Build short samples from the actual beginning and end of the TeX span."""
    text = visible_text(span["excerpt"]).strip()
    heading = ""
    if opening := _OPEN.match(text):
        environment = opening[1].removesuffix("*")
        if environment in _PRINTED or environment == "proof":
            text = text[opening.end():].strip()
            if closing := _CLOSE.search(text):
                if closing[1] == opening[1]:
                    text = text[:closing.start()].rstrip()
            if part == "proof" and environment == "proof":
                heading = (opening[2] or "Proof") + " "
            if part == "statement" and environment in _PRINTED:
                number = node.get("printed_number") or ""
                if re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", number):
                    heading = _PRINTED[environment] + " " + number + " "
    lines = text.splitlines()
    starts = [heading + "\n".join(lines[:size]) for size in range(1, min(4, len(lines)) + 1)]
    ends = ["\n".join(lines[-size:]) for size in range(1, min(4, len(lines)) + 1)]
    return starts, ends


def extended_fragments(view, span, node, part):
    """Additional visible TeX boundaries for unresolved locations only."""
    text = visible_text(span["excerpt"]).strip()
    if opening := _OPEN.match(text):
        if (part == "statement" and opening[1] in ("ex", "example") and not opening[2]
                and (close := _CLOSE.search(text)) and close[1] == opening[1]):
            number = node.get("printed_number") or ""
            if re.fullmatch(r"\d+(?:\.\d+)*", number):
                text = "Example " + number + " " + text[opening.end():close.start()].strip()
    # A trailing list command emits no text. Preserve the actual last item.
    text = re.sub(r"\\end\s*\{(?:enumerate|itemize|description)\}\s*$", "", text).rstrip()
    text = text.replace(r"\{", "{").replace(r"\}", "}")
    if part == "statement" and (title := re.match(r"^(\\[a-zA-Z]+)\{([^{}\\\n]+)\}\s*\n", text)):
        # A simple formatting wrapper must have a unique definition with no
        # inserted words. Require the heading itself in the PDF match.
        raw = re.sub(r"(?<!\\)%[^\n]*", "", inside(view, span["file"]).read_text())
        macro = re.escape(title[1])
        defs = re.findall(r"\\(?:re)?newcommand\s*\{" + macro + r"\}\s*\[1\]\s*\{([^\n]+)\}", raw)
        if len(defs) == 1 and re.fullmatch(r"(?:\\(?:par|smallskip|medskip|noindent))*\\text(?:it|bf)\{#1\.?\}(?:\\enspace)?", defs[0]):
            text = title[2] + "\n" + text[title.end():]
    lines = text.splitlines()
    return (["\n".join(lines[:i]) for i in range(1, min(4,len(lines))+1)],
            ["\n".join(lines[-i:]) for i in range(1, min(4,len(lines))+1)])


def literal_surface(value):
    """Normalize extraction spacing but retain case, operators and punctuation."""
    return "".join(unicodedata.normalize("NFKC", value).replace("−", "-").split())


def literal_anchor(fragment, *, extended=False):
    """Recognize an exact boundary containing a simple algebra display."""
    source = []
    offset = 0
    display = False
    # A tail with two explicit equations can be distinctive even if its
    # preceding line has a macro or the extractor reordered a decorated term.
    equalities = 0
    for match in _LEX.finditer(fragment):
        plain = fragment[offset:match.start()]
        source.append(plain)
        if match.lastgroup not in {"display", "math"}:
            return None
        surface = match[0]
        trim = 2 if surface.startswith((r"\(", r"\[", "$$")) else 1
        surface = _MATH_SPACING.sub("", surface[trim:-trim])
        surface = _SCRIPTS.sub(lambda token: token[1] or token[2], surface)
        if extended and match.lastgroup == "math" and re.fullmatch(r"\|[A-Za-z](?:\\setminus\s+[A-Za-z])?\|=\d+", surface):
            surface = re.sub(r"\\setminus\s+", lambda _: "\\", surface)
            equalities += 1
            source.append(surface)
            offset = match.end()
            continue
        if not _PLAIN_ALGEBRA.fullmatch(surface) or "_" in surface or "^" in surface:
            return None
        display |= match.lastgroup == "display" and "=" in surface and len(words(surface)) >= 4
        source.append(surface)
        offset = match.end()
    source.append(fragment[offset:])
    result = literal_surface("".join(source))
    return result if (display or equalities >= 2) and len(result) >= 24 else None


def equation_lead(excerpt):
    """A short printed prefix immediately followed by one labelled, simple equation."""
    source = re.sub(r"(?<!\\)%[^\n]*", "", excerpt).strip()
    equation = _EQUATION.search(source[:600])
    if not equation:
        return None
    prefix = source[:equation.start()].strip()
    if (len(words(prefix)) < 2 or len(literal_surface(prefix)) < 9
            or not re.fullmatch(r"[\w\s,.:;!?'-]+", prefix)):
        return None
    labels = _LABEL.findall(equation[0])
    if len(labels) != 1:
        return None
    body = _LABEL.sub("", equation[0]).split("}", 1)[1].rsplit(r"\end", 1)[0]
    body = _MATH_SPACING.sub("", body)
    body = _SCRIPTS.sub(lambda token: token[1] or token[2], body)
    if ("=" not in body or not _PLAIN_ALGEBRA.fullmatch(body) or "_" in body or "^" in body
            or len(words(body)) < 3):
        return None
    return prefix, literal_surface(body), labels[0]


def equivalence_anchor(fragment):
    """Literal case, operands and operators for prose with an inline isomorphism."""
    if r"\cong" not in fragment:
        return None
    parts, prose, offset = [], [], 0
    for match in _LEX.finditer(fragment):
        if match.lastgroup != "math":
            return None
        segment = fragment[offset:match.start()]
        prose.extend(words(segment))
        parts.append(segment)
        trim = 2 if match[0].startswith(r"\(") else 1
        body = re.sub(r"\\cong(?![a-zA-Z])", "≅", match[0][trim:-trim])
        body = _SCRIPTS.sub(lambda token: token[1] or token[2], _MATH_SPACING.sub("", body))
        if not _PLAIN_ALGEBRA.fullmatch(body.replace("≅", "=")) or "_" in body or "^" in body:
            return None
        parts.append(body)
        offset = match.end()
    parts.append(fragment[offset:])
    prose.extend(words(fragment[offset:]))
    surface = literal_surface("".join(parts))
    return surface if "≅" in surface and len(surface) >= 24 and len(prose) >= 3 else None


def equivalence_page(surface):
    """Recognize a Poppler tilde and equality overlaid in the same printed column."""
    chars = list(surface.replace("−", "-"))
    for match in re.finditer(r"∼[ \t]*\n(?P<indent> *)=", surface):
        col = match.start() - surface.rfind("\n", 0, match.start()) - 1
        if col == len(match["indent"]):
            chars[match.start()] = "≅"
            chars[match.end() - 1] = " "
    raw_offsets = [index for index, char in enumerate(chars) if not char.isspace()]
    return "".join(chars[index] for index in raw_offsets), raw_offsets


class FrozenPdfAnchors:
    def __init__(self, view, pdfs):
        self.view = view
        self.pages = {}
        self.normalized_pages = {}
        self.literal_pages = {}
        self.equivalence_pages = {}
        self.equation_tags = {}
        self.pdf_sha256 = {}
        self.text_sha256 = {}
        for pdf in pdfs:
            file = pdf["source"]
            texts = [inside(view, f"{file}.pages/{page:04}.txt") for page in range(1, pdf["pages"] + 1)]
            contents = [path.read_text(encoding="utf-8") for path in texts]
            self.normalized_pages[file] = [unicodedata.normalize("NFKC", content) for content in contents]
            self.pages[file] = [" ".join(words(content)) for content in contents]
            self.literal_pages[file] = [literal_surface(content) for content in contents]
            self.pdf_sha256[file] = file_sha256(inside(view, file))
            self.text_sha256[file] = [file_sha256(path) for path in texts]
            tags = {}
            for number, page in enumerate(contents, 1):
                for match in display_tags(page):
                    tags.setdefault(match["number"], []).append({
                        "page": number, "text_start": match.start("tag"), "text_end": match.end("tag"),
                        "matched_text": match["tag"], "page_text_sha256": self.text_sha256[file][number - 1]})
            self.equation_tags[file] = tags

    def edge(self, file, fragments):
        for fragment in fragments:
            if len(fragment) > 600 or not (pattern := anchor_pattern(fragment)):
                continue
            matches = []
            for page, text in enumerate(self.pages[file], 1):
                for match in pattern.finditer(text):
                    matches.append({"page": page, "text_start": match.start(1), "text_end": match.end(1),
                                    "matched_text": match[1], "page_text_sha256": self.text_sha256[file][page - 1]})
                    if len(matches) > 1:
                        break
                if len(matches) > 1:
                    break
            if len(matches) == 1:
                return matches[0]
        return None

    def equation_start(self, file, excerpt):
        parsed = equation_lead(excerpt)
        if not parsed:
            return None
        prefix, equation, label = parsed
        prefix_pattern = re.compile(r"(?<!\w)" + r"\s+".join(map(re.escape, prefix.split())) + r"\s*\Z")
        matches = []
        for number, surface in enumerate(self.normalized_pages[file], 1):
            for tag in _MARGIN_TAG.finditer(surface):
                if literal_surface(tag["display"]) != equation:
                    continue
                head = prefix_pattern.search(surface, max(0, tag.start() - 800), tag.start())
                if not head:
                    continue
                matches.append({"page": number, "text_start": len(literal_surface(surface[:head.start()])),
                                "text_end": len(literal_surface(surface[:tag.end("tag")])),
                                "matched_text": surface[head.start():tag.end("tag")].strip(),
                                "source_equation_label": label, "printed_tag": tag["tag"],
                                "page_text_sha256": self.text_sha256[file][number - 1]})
        return matches[0] if len(matches) == 1 else None

    def equivalence_edge(self, file, fragments):
        for fragment in fragments:
            if len(fragment) > 600 or not (anchor := equivalence_anchor(fragment)):
                continue
            if file not in self.equivalence_pages:
                self.equivalence_pages[file] = [equivalence_page(page) for page in self.normalized_pages[file]]
            matches = []
            for number, (page, offsets) in enumerate(self.equivalence_pages[file], 1):
                surface = self.normalized_pages[file][number - 1]
                for match in re.finditer(r"(?=(" + re.escape(anchor) + r"))", page):
                    start, end = offsets[match.start(1)], offsets[match.end(1) - 1] + 1
                    if (start and anchor[0].isalnum() and surface[start - 1].isalnum()
                            or end < len(surface) and anchor[-1].isalnum() and surface[end].isalnum()):
                        continue
                    matches.append({"page": number, "text_start": len(literal_surface(surface[:start])),
                                    "text_end": len(literal_surface(surface[:end])), "matched_text": surface[start:end],
                                    "page_text_sha256": self.text_sha256[file][number - 1]})
            if len(matches) == 1:
                return matches[0]
        return None

    def literal_edge(self, file, fragments, *, extended=False):
        for fragment in fragments:
            if len(fragment) > 600 or not (anchor := literal_anchor(fragment, extended=extended)):
                continue
            matches = []
            for page, text in enumerate(self.literal_pages[file], 1):
                position = text.find(anchor)
                if position < 0:
                    continue
                if matches or text.find(anchor, position + 1) >= 0:
                    break
                matches.append({"page": page, "text_start": position, "text_end": position + len(anchor),
                                "matched_text": anchor, "page_text_sha256": self.text_sha256[file][page - 1]})
            else:
                if matches:
                    return matches[0]
        return None

    def mixed_boundaries(self, file, start, end, literal_start, literal_end):
        """Order independently unique prose and display anchors on the same coordinate system."""
        def position(edge, literal):
            page = edge["page"]
            surface = self.normalized_pages[file][page - 1]
            if literal:
                offsets = [index for index, char in enumerate(surface) if not char.isspace()]
                return page, offsets[edge["text_start"]]
            words_before = self.pages[file][page - 1].count(" ", 0, edge["text_start"])
            token = list(_WORD.finditer(surface.casefold()))[words_before]
            offsets = [index for index, char in enumerate(surface) for _ in char.casefold()]
            return page, offsets[token.start()]

        # A known prose position remains authoritative. Use an exact display
        # only for the boundary without a unique prose match.
        if start and not end and literal_end and position(start, False) <= position(literal_end, True):
            return {**start, "match_kind": "prose"}, {**literal_end, "match_kind": "literal"}
        if end and not start and literal_start and position(literal_start, True) <= position(end, False):
            return {**literal_start, "match_kind": "literal"}, {**end, "match_kind": "prose"}
        return None

    def adjacent_enclosure(self, row):
        """Bound a missing edge using adjacent, independently unique prose on the same page."""
        start, end = row["anchors"]["start"], row["anchors"]["end"]
        if bool(start) == bool(end):
            return None
        source, file = row["source"], row["file"]
        raw = inside(self.view, source["file"]).read_text(encoding="utf-8")
        left, right = source["start_offset"], source["end_offset"]
        allowed = set(("ref eqref label quad qquad notag nonumber text mathbb mathrm mathbf mathcal mathit "
                       "frac sqrt bar overline bigl bigr left right cdot times cong to mapsto le ge leq geq in "
                       "nabla partial sum prod int alpha beta gamma delta eta sigma theta phi psi omega pi").split())
        for macro in re.finditer(r"(?m)^\s*\\(?:newcommand|DeclareMathOperator)\{\\([A-Za-z]+)\}"
                                 r"\{\\([A-Za-z]+)(?:\s+[A-Za-z]+)?\}\s*$", raw[:left]):
            if macro[2] in allowed:
                allowed.add(macro[1])
        # Only continuous, ordinary prose or algebra. Never cross a structural
        # boundary, float, comment, conditional or a page break to infer a page.
        runs = re.compile(r"(?<![\\a-zA-Z])[A-Za-z]+(?:[\s,.:;~!?-]+[A-Za-z]+){4,}\b")
        matches = list(runs.finditer(raw, right, min(len(raw), right + 450)) if start
                       else runs.finditer(raw, max(0, left - 450), left))
        for match in matches if start else reversed(matches):
            a, b = (left, match.end()) if start else (match.start(), right)
            block = raw[a:b]
            if len(block) > 1150 or "%" in raw[raw.rfind("\n", 0, a) + 1:b]:
                return None
            residue = re.sub(r"\\(?:begin|end)\{(?:equation|align|gather|aligned)\*?\}", "", block)
            if set(re.findall(r"\\([A-Za-z@]+)", residue)) - allowed:
                return None
            if raw.count(match[0]) != 1 or raw[match.end():match.end()+1].isalpha():
                continue
            adjacent = self.edge(file, [match[0]])
            if not adjacent:
                continue
            first, last = (start, adjacent) if start else (adjacent, end)
            gap = last["text_start"] - first["text_end"]
            if first["page"] != last["page"] or not 0 < gap <= 1150:
                return None
            return {"side": "following" if start else "preceding", "anchor": adjacent,
                    "source_start_offset": match.start(), "source_end_offset": match.end(),
                    "source_sha256": source["source_sha256"]}
        return None

    def equation_page(self, span, node, part, file, label):
        """Locate a printed, single numbered equation using its unique margin tag."""
        if part != "statement" or not label or not node.get("printed_number"):
            return None
        if not any(_LABEL.findall(match[0]) == [label] for match in _EQUATION.finditer(span["excerpt"])):
            return None
        tags = self.equation_tags[file].get(tag_number(node["printed_number"]), [])
        return tags[0] if len(tags) == 1 else None

    def additional_edges(self, row, span, node, part):
        if not span["file"].endswith(".tex"):
            return
        file = row["file"]
        left,right = extended_fragments(self.view, span, node, part)
        start,end = self.edge(file,left),self.edge(file,right)
        method = "tex-boundaries"
        if not ordered_edges(start,end):
            mixed = self.mixed_boundaries(file,start,end,self.literal_edge(file,left,extended=True),
                                          self.literal_edge(file,right,extended=True))
            if not mixed:
                return
            method,(start,end) = "tex-mixed-boundaries",mixed
        edges = dict(start=start,end=end)
        if any(x and x["page"] != edges[k]["page"] for k,x in row["anchors"].items()):
            return
        row.pop("reason")
        row.update(status="verified",method=method,start_page=start["page"],end_page=end["page"],
                   anchors=edges,pdf_sha256=self.pdf_sha256[file])

    def locate(self, span, node, part, selected_file):
        if page_source := _PAGE_FILE.fullmatch(span["file"]):
            file, page = page_source[1], int(page_source[2])
            if file in self.pages and 1 <= page <= len(self.pages[file]):
                return {"status": "verified", "method": "frozen-page", "file": file,
                        "start_page": page, "end_page": page, "tex_label": None, "source": span_binding(span, self.view),
                        "pdf_sha256": self.pdf_sha256[file]}
        if selected_file not in self.pages or not span["file"].endswith(".tex"):
            return {"status": "unresolved", "reason": "No unique frozen PDF and TeX source anchor for this passage."}
        bound = span_binding(span, self.view)
        labels = _LABEL.findall(re.sub(r"(?<!\\)%[^\n]*", "", span["excerpt"]))
        label = node["tex_label"] if part == "statement" and labels.count(node["tex_label"]) == 1 else None
        starts, ends = anchor_fragments(span, node, part)
        start, end = self.edge(selected_file, starts), self.edge(selected_file, ends)
        method = "tex-boundaries"
        if not ordered_edges(start, end):
            literal_start, literal_end = self.literal_edge(selected_file, starts), self.literal_edge(selected_file, ends)
            if ordered_edges(literal_start, literal_end):
                method, start, end = "tex-literal-boundaries", literal_start, literal_end
            elif mixed := self.mixed_boundaries(selected_file, start, end, literal_start, literal_end):
                method, (start, end) = "tex-mixed-boundaries", mixed
            elif not start or not end:
                # These fallbacks preserve case and every supported algebra operator.
                # Both use the same compact coordinates as the exact display matcher.
                lead = literal_start or (self.equation_start(selected_file, span["excerpt"]) if not start else None)
                tail = literal_end or (self.equivalence_edge(selected_file, ends) if not end else None)
                if not start and not end and ordered_edges(lead, tail):
                    method, start, end = "tex-rendered-boundaries", lead, tail
                elif mixed := self.mixed_boundaries(selected_file, start, end, lead, tail):
                    method, (start, end) = "tex-mixed-boundaries", mixed
        if method == "tex-mixed-boundaries" or ordered_edges(start, end):
            return {"status": "verified", "method": method, "file": selected_file,
                    "start_page": start["page"], "end_page": end["page"], "tex_label": label, "source": bound,
                    "anchors": {"start": start, "end": end}, "pdf_sha256": self.pdf_sha256[selected_file]}
        tag = self.equation_page(span, node, part, selected_file, label)
        if tag and all(edge is None or edge["page"] == tag["page"] for edge in (start, end)):
            return {"status": "verified", "method": "printed-equation-tag", "file": selected_file,
                    "start_page": tag["page"], "end_page": tag["page"], "tex_label": label, "source": bound,
                    "anchors": {"tag": tag}, "pdf_sha256": self.pdf_sha256[selected_file]}
        return {"status": "unresolved", "reason": "The two TeX boundaries did not match uniquely in source order.",
                "file": selected_file, "tex_label": label, "source": bound, "anchors": {"start": start, "end": end}}


def ordered_edges(start, end):
    return start and end and (start["page"], start["text_start"]) <= (end["page"], end["text_start"])


def requested_ranges(finding):
    """Return a structured locator-only request, without interpreting review prose."""
    ranges = finding.get("pdf_locator_ranges") or []
    parts = finding.get("pdf_locator_parts") or []
    if (finding.get("kind") != "inventory" or finding.get("scope") != "source" or not finding.get("source")
            or any(finding.get(field) for field in ("registry_edits", "step", "component", "certificate", "use", "contribution"))
            or not ranges or sorted(row["part"] for row in ranges) != sorted(set(parts))):
        return None
    if any(row["start_page"] > row["end_page"] for row in ranges):
        return None
    return tuple(sorted((row["part"], row["file"], row["start_page"], row["end_page"]) for row in ranges))


def verified_request(finding, anchors, view):
    ranges = requested_ranges(finding)
    if not ranges:
        return False
    try:
        source = span_binding(finding["source"], view)
    except (ContractError, FileNotFoundError):
        return False
    for part, file, start, end in ranges:
        row = anchors.get(finding["node"], {}).get(part, {})
        if row.get("status") != "verified" or (row["file"], row["start_page"], row["end_page"]) != (file, start, end):
            return False
        registered = row["source"]
        fields = ("file", "source_sha256", "start_offset", "end_offset", "excerpt_sha256")
        if any(source[key] != registered[key] for key in fields):
            return False
    return True


def check_pdf_anchors(inventory, view, pdfs, *, update=False):
    """Compare each authored page with its verified source boundaries."""
    if not pdfs:
        return {"bindings": {}, "corrections": []}
    index = FrozenPdfAnchors(view, pdfs)
    from .pdf_exact import ExactPage
    exact = ExactPage(index, inventory["nodes"])
    from .pdf_print import PrintOrder
    print_order = PrintOrder(index, pdfs, exact)
    fields = {"statement": ("source", "pdf_location"), "proof": ("proof_source", "proof_pdf_location")}
    bindings = {}
    for node in inventory["nodes"]:
        sections = {}
        for part, (source_field, location_field) in fields.items():
            if not (span := node[source_field]):
                continue
            location = node[location_field]
            selected = location["file"] if location else next(iter(index.pages)) if len(index.pages) == 1 else None
            sections[part] = index.locate(span, node, part, selected)
            row = sections[part]
            if row["status"] == "unresolved" and row.get("source"):
                anchor = (exact.match(selected, span, binding=row["source"]) or
                          exact.surrounding_text(selected, span, row["source"]))
                if anchor and all(e is None or e["page"] == anchor["page"] for e in row["anchors"].values()):
                    row.pop("reason")
                    row.update(status="verified", method="tex-entire-passage", start_page=anchor["page"],
                               end_page=anchor["page"], anchors={"entire": anchor}, pdf_sha256=index.pdf_sha256[selected])
                elif (not any(row["anchors"].values()) and (edges := exact.equation_edges(selected, span))):
                    first, last = edges
                    row.pop("reason")
                    row.update(status="verified", method="tex-tagged-boundaries", start_page=first["page"],
                               end_page=last["page"], anchors={"start": first, "end": last},
                               pdf_sha256=index.pdf_sha256[selected])
                elif not any(row["anchors"].values()) and (edges := exact.adjacent_displays(selected, span)):
                    first, last = edges
                    row.pop("reason")
                    row.update(status="verified", method="tex-consecutive-pages", start_page=first["page"],
                               end_page=last["page"], anchors={"start":first,"end":last},
                               pdf_sha256=index.pdf_sha256[selected])
                if row["status"] == "unresolved":
                    print_order.resolve(row, span, node, part)
        bindings[node["id"]] = sections
    # A formula can be fixed to one page through its enclosing verified
    # same-page range. Cross-page ranges cannot locate their individual pieces.
    enclosures = [row for parts in bindings.values() for row in parts.values()
                  if row["status"] == "verified" and row.get("method") != "printed-equation-tag"
                  and row["start_page"] == row["end_page"]]
    corrections = []
    for node in inventory["nodes"]:
        for part, row in bindings[node["id"]].items():
            if row["status"] == "unresolved" and row.get("source"):
                source = row["source"]
                matches = [outer for outer in enclosures if outer["file"] == row["file"]
                           and outer["source"]["file"] == source["file"]
                           and outer["source"]["start_offset"] <= source["start_offset"]
                           and source["end_offset"] <= outer["source"]["end_offset"]]
                if matches and len({outer["start_page"] for outer in matches}) == 1:
                    enclosing = min(matches, key=lambda outer: outer["source"]["end_offset"] - outer["source"]["start_offset"])
                    page = enclosing["start_page"]
                    if all(edge is None or edge["page"] == page for edge in row["anchors"].values()):
                        row.pop("reason")
                        row.update(status="verified", method="contained-on-verified-page", start_page=page, end_page=page,
                                   pdf_sha256=enclosing["pdf_sha256"],
                                   enclosure={key: enclosing[key] for key in ("source", "anchors") if key in enclosing})
                if row["status"] == "unresolved" and not matches and (nearby := index.adjacent_enclosure(row)):
                    page = nearby["anchor"]["page"]
                    row.pop("reason")
                    row.update(status="verified", method="same-page-adjacent-prose", start_page=page, end_page=page,
                               pdf_sha256=index.pdf_sha256[row["file"]], enclosure=nearby)
            if row["status"] == "unresolved" and row.get("source") and not matches:
                index.additional_edges(row, node[fields[part][0]], node, part)
            if row["status"] != "verified":
                continue
            location_field = fields[part][1]
            previous = node[location_field]
            if previous and (previous["file"], previous["page"]) == (row["file"], row["start_page"]):
                continue
            current = {"file": row["file"], "page": row["start_page"], "box": None}
            corrections.append({"node": node["id"], "part": part, "previous": previous, "current": current})
            if update:
                node[location_field] = current
    return {"bindings": bindings, "corrections": corrections}
