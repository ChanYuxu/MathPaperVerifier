"""Locator-only certificates from the frozen PDF content stream.

Use the second Poppler ordering for formulas, typeset references, lists and
floats. Never execute TeX or substitute an author's page prediction. A
location does not certify the formula, diagram or mathematical interpretation.
"""
from collections import Counter
from hashlib import sha256
import re
import unicodedata

from .contracts import require
from .files import inside, file_sha256
from .pdf_anchors import _EQUATION, _LABEL, _PRINTED, tag_number
from .pdf_exact import _MATH, numeric_bibliography


def split_pages(blob):
    pages = blob.decode("utf-8", "replace").split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    return pages


def freeze_print_order(view, name, count, blob):
    """The sidecar is controller-produced and linked to this particular PDF."""
    require(len(split_pages(blob)) == count, "The PDF text extractions disagree on physical pages.")
    path = inside(view, name + ".pages/print-order.raw", exists=False)
    with path.open("xb") as stream:
        stream.write(blob)
    return {"pdf_sha256": file_sha256(inside(view, name)),
            "sha256": sha256(blob).hexdigest()}


def compact(text):
    text = unicodedata.normalize("NFKC", text)
    return "".join(text.replace("−", "-").replace("’", "'").split())


# These are printed glyphs (including legacy newtx glyph slots), not a
# translation of mathematical operators. Retain operands, signs and case.
_GLYPH = {**_MATH, "unlhd": "⊴", "setminus": "\\", "cup": "∪", "cap": "∩",
          "emptyset": "∅", "varnothing": "∅", "ell": "l", "bmod": "mod", "equiv": "≡",
          "ne": "≠", "neq": "≠", "prime": "′", "not": "\u0338",
          "times": "×", "subseteq": "⊆", "subset": "⊂", "infty": "∞",
          "cdot": "·", "vee": "∨", "wedge": "∧", "Longrightarrow": "=⇒", "leqslant": "≤", "geqslant": "≥",
          "quad": "", "qquad": "", "rm": ""}
_STYLE = r"(?:mathrm|mathsf|mathbb|mathit|mathcal|mathbf|operatorname|text|emph|textit|mathrel)"
_FORMAT = re.compile(r"\\" + _STYLE + r"\s*\{([^{}]*)\}")
_ALIAS = re.compile(r"(?m)^[ \t]*\\(?:newcommand|DeclareMathOperator)\{\\([A-Za-z]+)\}"
                    r"\{((?:[^{}\n]|\{[^{}\n]*\})+)\}[ \t]*$")
_CMD = re.compile(r"\\([a-zA-Z@]+|.)", re.S)
_REDEFINE = re.compile(r"\\(?:[egx]?def|let|renewcommand|providecommand|newcommand|DeclareMathOperator)"
                       r"\*?\s*\{?\s*\\([A-Za-z@]+)")
_CITE = re.compile(r"\\cite(?:\[([A-Za-z0-9~ .,]+)\])?\{([\w:.,-]+)\}")
_REF = re.compile(r"\\(eqref|ref)\{([\w:.-]+)\}")
_ITEM = re.compile(r"\\item\b")
_CLOSE = re.compile(r"\\end\{(?:proof|thm|lem|lemma|cor|prop|theorem|proposition|corollary|definition|ex)\*?\}\s*$")
_SCRIPTS = re.compile(r"[_^](?:\{([^{}]+)\}|([A-Za-z0-9]))")
_CAPTION = re.compile(r"\\caption\{((?:[^{}]|\{[^{}]*\})+)\}")
_FIGURE = re.compile(r"\\begin\{figure\}(?:\[[htbp!]+\])?\s*(?:\\centering\s*)?"
                     r"\\begin\{tikzpicture\}.*?\\end\{tikzpicture\}\s*"
                     r"(\\caption\{(?:[^{}]|\{[^{}]*\})+\})\s*(?:\\label\{[^{}]+\})?\s*\\end\{figure\}", re.S)


class Unsupported(ValueError):
    pass


def symbols(source):
    """Recognize only unambiguous local one-symbol and text aliases."""
    counts = Counter(_REDEFINE.findall(source))
    glyphs = {k: v for k, v in _GLYPH.items() if not counts[k]}
    if re.search(r"\\usepackage(?:\[[^\]]*\])?\{newtxmath\}", source):
        glyphs.update({k:v for k,v in {"leadsto": "{", "widetilde":"e", "widehat":"b"}.items()
                       if not counts[k]})
    for name, value in _ALIAS.findall(source):
        if counts[name] != 1 or name in _GLYPH:
            continue
        value = _FORMAT.sub(r"\1", value)
        if re.fullmatch(r"(?:[A-Za-z]+|\\#[A-Za-z]+)", value):
            glyphs[name] = value.replace(r"\#", "#")
        elif m := re.fullmatch(r"\\mathcal\s+([A-Z])", value):
            glyphs[name] = m[1]
        elif m := re.fullmatch(r"(\\not\\!)?\\([a-zA-Z]+)", value):
            if m[2] in glyphs:
                glyphs[name] = ("\u0338" if m[1] else "") + glyphs[m[2]]
    return glyphs


class PageText:
    def __init__(self, raw):
        self.text = unicodedata.normalize("NFKC", raw).replace("−", "-").replace("’", "'")
        self.sha = sha256(raw.encode()).hexdigest()
        self.offsets = [i for i, char in enumerate(self.text) if not char.isspace()]
        self.flat = "".join(self.text[i] for i in self.offsets)

    def occurrences(self, literal):
        pos = self.flat.find(literal)
        while pos >= 0:
            end = pos + len(literal)
            left, right = self.offsets[pos], self.offsets[end-1]+1
            if not ((left and self.text[left-1].isalnum() and literal[0].isalnum())
                    or (right < len(self.text) and self.text[right].isalnum() and literal[-1].isalnum())):
                yield pos, end
            pos = self.flat.find(literal, pos+1)


class Vocabulary:
    def __init__(self, raw, pages, named, tags):
        self.raw = raw
        self.pages = pages
        self.glyphs = symbols(raw)
        self.bib = numeric_bibliography(raw)
        self.names = named
        self.labels = Counter(_LABEL.findall(raw))
        self.tags = tags
        self.equations = {}
        self.captions = {}
        for m in _EQUATION.finditer(raw):
            labels = _LABEL.findall(m[0])
            if len(labels) == 1 and self.labels[labels[0]] == 1:
                self.equations[labels[0]] = _LABEL.sub("", m[0][len(r"\begin{equation}"):-len(r"\end{equation}")])
        for m in _CAPTION.finditer(raw):
            label = _LABEL.match(raw, m.end())
            if label and self.labels[label[1]] == 1:
                self.captions[label[1]] = m[1]

    def glyph(self, m):
        name = m[1]
        if name in self.glyphs:
            return self.glyphs[name]
        if name in ("{", "}", "#"):
            return name
        if name in (" ", ",", "!", ";", ":", "[", "]", "(", ")", "\\"):
            return ""
        raise Unsupported

    def literal(self, source):
        if not source.strip() or "%" in source or "\ufffd" in source:
            raise Unsupported
        source = _FORMAT.sub(r" \1 ", source)
        source = re.sub(r"(?<=\w)'(?=[,)=\\])", "′", source)
        source = re.sub(r"\\pmod\s+(\d+)\b", r"(mod \1)", source)
        source = source.replace("$", " ").replace("~", " ")
        for _ in range(2):
            source = _SCRIPTS.sub(lambda m: " " + (m[1] or m[2]) + " ", source)
        if re.search(r"(?<!\\)[{}_^]", source):
            raise Unsupported
        return compact(_CMD.sub(self.glyph, source))

    def cite(self, match):
        numbers = []
        for key in match[2].split(","):
            num = self.bib.get(key)
            if not num or sum(len(re.findall(r"(?m)^[ \t]*\["+num+r"\][ \t]+\S", p.text)) for p in self.pages) != 1:
                raise Unsupported
            numbers.append(num)
        return "[" + ",".join(numbers + ([match[1]] if match[1] else [])) + "]"

    def equation(self, key):
        if key not in self.equations:
            raise Unsupported
        literal = self.literal(self.equations[key])
        if len(literal) < 10:
            raise Unsupported
        matches = [(m[1], page) for page, p in enumerate(self.pages, 1)
                   for m in re.finditer(re.escape(literal) + r"\((\d+(?:\.\d+)*)\)", p.flat)]
        if len(matches) != 1:
            raise Unsupported
        number, page = matches[0]
        tags = self.tags.get(number, [])
        if tags and (len(tags) != 1 or tags[0]["page"] != page):
            raise Unsupported
        return number

    def reference(self, m):
        kind, key = m.groups()
        if self.labels[key] != 1:
            raise Unsupported
        if kind == "eqref":
            return "(" + self.equation(key) + ")"
        if len(self.names.get(key, ())) == 1:
            label, num = next(iter(self.names[key]))
            pattern = r"(?m)^[ \t]*" + re.escape(label) + r"\s+" + re.escape(num) + r"\.\s+"
            if sum(len(re.findall(pattern, p.text)) for p in self.pages) == 1:
                return num
        if key in self.captions:
            caption = self.literal(self.captions[key])
            matches = [m[1] for p in self.pages for m in
                       re.finditer(r"(?:Table|Figure)([0-9.]+):" + re.escape(caption), p.flat)]
            if len(matches) == 1:
                return matches[0]
        raise Unsupported

    def render(self, src):
        def display(m):
            labels = _LABEL.findall(m[0])
            if len(labels) != 1:
                raise Unsupported
            key = labels[0]
            if self.equations.get(key, "").strip() != _LABEL.sub("", m[0][len(r"\begin{equation}"):-len(r"\end{equation}")]).strip():
                raise Unsupported
            return self.equations[key] + "(" + self.equation(key) + ")"

        def items(m):
            body = _ITEM.split(m[1])
            if body[0].strip() or len(body) > 11 or re.search(r"\\item\s*\[", m[1]):
                raise Unsupported
            numerals = ("i","ii","iii","iv","v","vi","vii","viii","ix","x")
            return " ".join("("+n+") "+t for n,t in zip(numerals,body[1:]))

        src = re.sub(r"\\begin\{enumerate\}(.*?)\\end\{enumerate\}", items, src, flags=re.S)
        src = re.sub(r"^\s*\\item\b(?!\s*\[)", "", src)
        src = _EQUATION.sub(display, src)
        src = _REF.sub(self.reference, src)
        src = _CITE.sub(self.cite, src)
        return self.literal(_LABEL.sub("", src))

    def clipped(self, source, binding):
        if source.count(r"\begin{equation}") == source.count(r"\end{equation}") + 1:
            extra = re.match(r"\s*\\end\{equation\}", self.raw[binding["end_offset"]:])
            if not extra:
                raise Unsupported
            source += extra[0]
        return source


class PrintOrder:
    """Read a separately hashed, controller-produced extraction, at most once."""

    def __init__(self, index, pdfs, exact):
        self.index = index
        self.pages = {}
        self.vocabularies = {}
        self.named = exact.named
        for pdf in pdfs:
            if not (record := pdf.get("print_order")):
                continue
            name = pdf["source"]
            path = inside(index.view, name + ".pages/print-order.raw")
            blob = path.read_bytes()
            require(record["pdf_sha256"] == index.pdf_sha256[name] and sha256(blob).hexdigest() == record["sha256"],
                    "Print-order evidence differs from the frozen edition.")
            pages = split_pages(blob)
            require(len(pages) == pdf["pages"], "Inconsistent PDF print-order page count.")
            self.pages[name] = [PageText(text) for text in pages]

    def vocabulary(self, name, file):
        if (name, file) not in self.vocabularies:
            raw = inside(self.index.view, name).read_text(encoding="utf-8")
            self.vocabularies[name, file] = Vocabulary(raw, self.pages[file], self.named, self.index.equation_tags[file])
        return self.vocabularies[name, file]

    def match(self, file, literal):
        if len(literal) < 17 or sum(ch.isalnum() for ch in literal) < 10:
            return None
        found = None
        for number, page in enumerate(self.pages[file], 1):
            for a, b in page.occurrences(literal):
                if found:
                    return None
                found = dict(page=number, text_start=a, text_end=b, matched_text=literal,
                             page_text_sha256=page.sha, match_kind="print-order-nfkc-compact")
        return found

    def across_break(self, file, literal):
        """Require a single uninterrupted rendering across two adjacent pages.

        Both fragments must independently identify the same two pages. The
        sole permissible interruption is the physical page number on its own
        final line. An earlier layout anchor must corroborate the page pair.
        """
        if len(literal) < 56:
            return None
        pages = self.pages[file]
        pairs = []
        for page, (left,right) in enumerate(zip(pages,pages[1:]),1):
            if not re.search(r"(?:^|\n)[ \t]*"+str(page)+r"\s*\Z",left.text):
                continue
            body = left.flat[:-len(str(page))]
            pos = body.find(literal[:28])
            while pos >= 0:
                fragment = body[pos:]
                remaining = literal[len(fragment):]
                if literal.startswith(fragment) and len(remaining)>=28 and right.flat.startswith(remaining):
                    a,b = self.match(file,fragment),self.match(file,remaining)
                    if (a and b and a["page"] == page and b["page"] == page+1
                            and a["text_start"] == pos and b["text_start"] == 0):
                        pairs.append((a,b))
                pos = body.find(literal[:28],pos+1)
        return pairs[0] if len(pairs)==1 else None

    def render_span(self, v, span, node, part, binding):
        src = span["excerpt"].strip()
        number = tag_number(node.get("printed_number"))
        figure = _FIGURE.fullmatch(src)
        if figure:
            if (re.search(r"\\(?:newpage|clearpage|pagebreak|captionof|input|include)\b", src)
                    or src.count(r"\end{figure}") != 1):
                raise Unsupported
            if not number or src.count(r"\caption") != 1 or src.count(r"\begin{figure}") != 1:
                raise Unsupported
            # A LaTeX figure float is indivisible. Bind its numbered caption,
            # never claim that extracted text verifies the drawing.
            caption = _CAPTION.fullmatch(figure[1])[1]
            return "Figure " + number + ": " + caption, "float-caption"
        if r"\begin{table}" in src or r"\begin{tabular}" in src:
            if not number or not _CAPTION.search(src):
                raise Unsupported
            src = re.sub(r"^\\begin\{table\}(?:\[[htbp!]+\])?\s*(?:\\centering\s*)?", "", src)
            src = _CAPTION.sub(lambda m: "Table " + number + ": " + m[1], src)
            src = re.sub(r"\\begin\{tabular\}\{(?:@\{\}|[lcr|])+\}|\\end\{(?:tabular|table)\}"
                         r"|\\(?:toprule|midrule|bottomrule)\b", "", src)
        if "&" in src:
            if r"\\" not in src or src.count("&") < 2:
                raise Unsupported
            src = src.replace("&", " ")
        opening = re.match(r"\\begin\{([a-z]+)\}(?:\\label\{[^{}]+\})?", src)
        if opening:
            label = {**_PRINTED, "ex": "example"}.get(opening[1])
            if label and number and part == "statement":
                src = label.title() + " " + number + ". " + src[opening.end():]
            elif opening[1] == "proof" and part == "proof":
                src = "Proof. " + src[opening.end():]
        src = _CLOSE.sub("", src).strip()
        src = v.clipped(src, binding)
        key = node.get("tex_label")
        if (part == "statement" and number and key and key in v.equations
                and key in _LABEL.findall(src) and number != v.equation(key)):
            raise Unsupported
        return src, "print-passage"

    def resolve(self, row, span, node, part):
        file = row.get("file")
        if file not in self.pages or len(span["excerpt"]) > 12000:
            return
        v = self.vocabulary(span["file"], file)
        try:
            src, method = self.render_span(v, span, node, part, row["source"])
        except Unsupported:
            return
        start, end = row["anchors"]["start"], row["anchors"]["end"]
        try:
            literal = v.render(src)
            match = self.match(file, literal)
        except Unsupported:
            literal, match = "", None
        if match:
            first = last = match
            anchors = {"entire": match}
        else:
            if (method == "float-caption" or bool(start) == bool(end) or "%" in src
                    or re.search(r"\\(?:begin\{(?:figure|table|verbatim)|(?:newpage|clearpage|pagebreak|input|include|if\w*)\b)", src)):
                return
            # Keep an unambiguous pre-existing boundary and corroborate
            # both ends in one coordinate system, in source order.
            lines = src.splitlines()
            def boundary(at_start):
                for n in range(1, min(len(lines), 6) + 1):
                    chunk = "\n".join(lines[:n] if at_start else lines[-n:])
                    if len(chunk) > 800:
                        break
                    try:
                        arrow = self.match(file, v.render(chunk))
                    except Unsupported:
                        continue
                    if arrow and len(arrow["matched_text"]) >= 28:
                        return arrow
            first, last = boundary(True), boundary(False)
            method = "print-boundaries"
            if not first or not last:
                pair = self.across_break(file,literal)
                if not pair:
                    return
                first,last = pair
                method = "print-adjacent-pages"
            if (first["page"], first["text_end"]) > (last["page"], last["text_start"]):
                return
            anchors = {"start":first, "end":last}
        if (start and first["page"] != start["page"]) or (end and last["page"] != end["page"]):
            return
        row.pop("reason", None)
        row.update(status="verified", method=method, start_page=first["page"], end_page=last["page"],
                   anchors=anchors, pdf_sha256=self.index.pdf_sha256[file])

