"""Unique same-page locations of entire TeX passages in frozen page text.

This is a conservative locator for short algebraic displays. It does not run
TeX, infer missing pages or attest mathematical equivalence. Unsupported
notation, repeated matches and missing printed labels require review.
"""
from collections import Counter, defaultdict
import re

from .files import inside
from .pdf_anchors import (_LABEL, _SCRIPTS, _MATH_SPACING, _EQUATION, _GREEK, _OPEN, _PRINTED, _MARGIN_TAG,
                          equivalence_page, literal_surface, tag_number, words)

_COMMAND = re.compile(r"\\([a-zA-Z@]+)")
_SIMPLE = re.compile(r"[A-Za-z0-9\s\-\.,;:!?/'+=*()\[\]α-ω∈∇≅≤≥→∂§]+")
_NAMED = re.compile(r"\b(Lemma|Theorem|Corollary|Proposition|Definition|Claim)[ ~]+\\ref\{([^{}]+)\}")
_CITED = re.compile(r"~?\\cite(?:\[(?:\\S\s*(?P<section>\d+(?:\.\d+)*)|"
                    r"(?P<note>proof of (?:Theorem|Lemma|Proposition|Corollary)[~ ]\d+(?:\.\d+)*"
                    r"(?:, case[~ ]\(\d+\))?))\])?\{(?P<key>[a-zA-Z0-9:._-]+)\}")
_EQUATION_REF = re.compile(r"\\eqref\s*\{([^{}]+)\}")
_ALIGN = re.compile(r"\\begin\{align\}(.*?)\\end\{align\}",re.S)
_GREEK_LETTER = {k: v for k, v in _GREEK.items() if v.strip()}
_MATH = {**_GREEK_LETTER, "cong": "≅", "in": "∈", "nabla": "∇", "le": "≤",
         "ge": "≥", "leq": "≤", "geq": "≥", "to": "→", "partial": "∂"}
_ALIAS = re.compile(r"(?m)^[ \t]*\\(?:newcommand|DeclareMathOperator)\{\\([A-Za-z]+)\}"
                    r"\{\\([A-Za-z]+)(?:\s+([A-Z]))?\}[ \t]*$")


def aliases(raw):
    value = {}
    for name, token, arg in _ALIAS.findall(raw):
        symbol = _MATH.get(token) if not arg else arg if token == "mathbb" else None
        if (symbol and name not in _MATH and sum(n == name for n, *_ in _ALIAS.findall(raw)) == 1
                and not re.search(r"\\(?:def|let|renewcommand|providecommand)\s*\{?\\%s\b" % re.escape(name), raw)):
            value[name] = symbol
    return value


def rendered(source, labels, extra, *, cited_prose=False):
    """Recognize a restricted alphabet. Neither operators nor operands are wildcards."""
    if len(source) > 1100 or "%" in source or source.count("$") % 2 or "$$" in source:
        return None
    used = {}
    # An entire prose sentence may contain a scripted variable rather than
    # an equation. Require a known macro, both scripts and the whole sentence.
    scripted_sentence = (source.strip().endswith(".") and source.count("$") == 2 and
                         len(words(re.sub(r"\$[^$]+\$", "", source))) >= 8 and
                         any(a in extra and b in extra for a,b in re.findall(
                             r"\$\\([A-Za-z]+)\^\d_\{\\([A-Za-z]+)\}\$",source)))

    def number(m):
        if tag := labels.get(m[1]):
            used[m[1]] = tag
            return tag
        return m[0]

    def display(m):
        span = m[0]
        keys = _LABEL.findall(span)
        if len(keys) != 1 or keys[0] not in labels:
            return span
        formula = _LABEL.sub("", span).split("}", 1)[1].rsplit(r"\end", 1)[0]
        return formula + number(_LABEL.search(span))

    def aligned(m):
        # Exactly one printed equation number on the final line. The
        # complete display and all its visible operands must match in order.
        rows = m[1].strip().split(r"\\")
        if (len(rows) < 2 or len(_LABEL.findall(m[1])) != 1
                or not _LABEL.search(rows[-1]) or any(
                    row.count("&") != 1 or not re.search(r"&\s*=",row) for row in rows)):
            return m[0]
        components = []
        for line in rows[:-1]:
            if not (marker := re.search(r"\\(?:notag|nonumber)\s*\Z",line)):
                return m[0]
            components.append(line[:marker.start()].replace("&",""))
        components.append(rows[-1].replace("&",""))
        return r"\begin{equation}" + " ".join(components) + r"\end{equation}"

    source = _ALIGN.sub(aligned, source)
    source = _EQUATION.sub(display, source)
    # A single line inside a display can also carry a printed tag.
    trailing = _LABEL.search(source)
    if trailing and ("=" in source or r"\cong" in source) and not source[trailing.end():].strip():
        source = source[:trailing.start()] + number(trailing)
    source = _EQUATION_REF.sub(number, source)
    source = re.sub(r"\\(?:bigl|bigr|left|right)(?=[()[\]])", "", source)
    source = _MATH_SPACING.sub("", source.replace("$", ""))
    if source.count(r"\[") != source.count(r"\]") or source.count(r"\(") != source.count(r"\)"):
        return None
    source = re.sub(r"\\[\[\]()]", "", source)
    symbols = {**_MATH, **extra}
    source = _COMMAND.sub(lambda m: symbols.get(m[1], m[0]), source)
    source = _SCRIPTS.sub(lambda m: m[1] or m[2], source)
    surface = literal_surface(source)
    prose = (cited_prose and len(surface) >= 80 and len(words(source)) >= 15
             or scripted_sentence and len(surface) >= 40)
    if (not _SIMPLE.fullmatch(source) or len(surface) < 18 or len(words(source)) < 4
            or not (prose or any(symbol in surface for symbol in ("=", "≅", "∈")))):
        return None
    return surface, used


def numeric_bibliography(raw):
    """Recognize only a single, uncustomized numbered list for literal location."""
    begin, end = r"\begin{thebibliography}", r"\end{thebibliography}"
    if (raw.count(begin) != 1 or raw.count(end) != 1
            or re.search(r"\\(?:setcounter|addtocounter|bibpunct|bibstyle|bibliographystyle)\b", raw)):
        return {}
    block = raw.split(begin, 1)[1].partition(end)
    if not block[1]:
        return {}
    keys = re.findall(r"(?m)^[ \t]*\\bibitem\{([a-zA-Z0-9:._-]+)\}", block[0])
    if len(keys) != len(set(keys)) or len(keys) != raw.count(r"\bibitem"):
        return {}
    return {key: str(i) for i,key in enumerate(keys, 1)}


class ExactPage:
    def __init__(self, index, nodes):
        self.index = index
        self.pages = {}
        self.labels = defaultdict(set)
        self.sources = {}
        self.named = defaultdict(set)
        self.bibliographies = {}
        self.display_origins = {}
        for n in nodes:
            label, num = n.get("tex_label"), tag_number(n.get("printed_number"))
            if label and num and isinstance(num, str) and _LABEL.findall(n["source"]["excerpt"]).count(label) == 1:
                self.labels[label].add(num)
                start = _OPEN.match(n["source"]["excerpt"].strip())
                if start and (kind := _PRINTED.get(start[1])):
                    self.named[label].add((kind.title(), num))

    def display_origin(self, name, file, key, extra):
        """Read a tag beside an exact labelled equation with no separate numbered node.

        A use of eqref can never supply its own printed number. Require a
        distinct source display, adjacent prose and a unique frozen margin tag.
        """
        raw = inside(self.index.view,name).read_text(encoding="utf-8")
        candidates = [m for m in _EQUATION.finditer(raw) if _LABEL.findall(m[0])==[key]]
        if len(candidates)!=1:
            return None
        eq = candidates[0]
        head = raw[:eq.start()].rsplit("\n",2)
        if (len(head)<2 or head[-1].strip() or len(head[-2])>128 or "%" in eq[0]
                or raw[eq.end():].split("\n",1)[0].strip()):
            return None
        lead = head[-2].strip()
        body = _LABEL.sub("",eq[0]).split("}",1)[1].rsplit(r"\end",1)[0].strip()
        if ("=" not in body or "\n" in body or not re.match(r"[A-Za-z]",lead)
                or len(re.findall(r"\b[A-Za-z]{2,}\b",re.sub(r"\$[^$]*\$","",lead)))<2):
            return None
        expression = rendered(lead+" "+body,{},extra)
        symbols = {**_MATH,**extra}
        formula = literal_surface(_COMMAND.sub(lambda m:symbols.get(m[1],m[0]),body))
        if (not expression or expression[1] or len(formula)<7 or not expression[0].endswith(formula)
                or not _SIMPLE.fullmatch(formula)):
            return None
        token = expression[0]
        before = token[:-len(formula)]
        matches = []
        for page,text in enumerate(self.index.normalized_pages[file],1):
            for tag in _MARGIN_TAG.finditer(text):
                # Match the full standalone line, not a suffix of a longer equation.
                if literal_surface(tag["display"]) != formula:
                    continue
                prefix = literal_surface(text[:tag.start()])
                if not before or not prefix.endswith(before) or (
                        len(prefix)>len(before) and prefix[-len(before)-1].isalnum()):
                    continue
                matches.append(dict(page=page, tex_label=key, printed_tag=tag["tag"], number=tag["number"],
                                    tex_start=eq.start(),tex_end=eq.end(),matched_text=token,
                                    page_text_sha256=self.index.text_sha256[file][page-1]))
        if len(matches)==1 and len(self.index.equation_tags[file].get(matches[0]["number"],[]))==1:
            return matches[0]

    def expand_refs(self, name, file, seen, source):
        """Use each explicit named or bibliographic label only at a unique printed entry."""
        pages = self.index.normalized_pages[file]
        used = {}
        def unique_heading(pattern):
            return sum(len(re.findall(pattern, page, flags=re.M)) for page in pages) == 1
        def named(m):
            key = m[2]
            if seen[key] != 1 or len(self.named[key]) != 1 or len(self.labels[key]) != 1:
                return m[0]
            kind, num = next(iter(self.named[key]))
            if kind != m[1] or not re.fullmatch(r"(?:[A-Z]\.)?\d+(?:\.\d+)*", num):
                return m[0]
            if not unique_heading(r"^[ \t]*" + kind + r"[ \t]+" + re.escape(num) + r"\.[ \t]+(?=\S)"):
                return m[0]
            used[key] = num
            return kind + " " + num
        def citation(m):
            num = self.bibliographies[name].get(m["key"])
            if not num or not unique_heading(r"^[ \t]*\[" + num + r"\][ \t]+(?=\S)"):
                return m[0]
            used["cite:" + m["key"]] = num
            note = "§" + m["section"] if m["section"] else (m["note"] or "").replace("~"," ")
            return " [" + num + (", " + note if note else "") + "]"
        return _CITED.sub(citation, _NAMED.sub(named, source)), used

    def equation_edges(self, file, span):
        """Match the whole leading labelled equation and the entire closing calculation."""
        source = span["excerpt"]
        first = _EQUATION.search(source, 0, 650)
        if not first or not _LABEL.search(first[0]) or len(words(source[:first.start()])) < 2:
            return None
        split = source.rfind(r"\]")
        if split < first.end() or r"\eqref" not in source[split+2:] or r"\cong" not in source[split+2:]:
            return None
        a = self.match(file, dict(span, excerpt=source[:first.end()]))
        b = self.match(file, dict(span, excerpt=source[split+2:]))
        if (a and b and a["printed_tags"] and b["printed_tags"]
                and (a["page"], a["text_end"]) <= (b["page"], b["text_start"])):
            return a, b

    def adjacent_displays(self, file, span):
        """Verify both halves in full, with no gap except a single physical folio."""
        raw = span["excerpt"]
        if len(raw) > 2000 or raw.count(r"\[") != raw.count(r"\]") or not 1 <= raw.count(r"\]") <= 6:
            return None
        candidates = []
        for mark in re.finditer(r"\\\]", raw):
            left, right = raw[:mark.end()], raw[mark.end():]
            if len(left.strip()) < 48 or len(right.strip()) < 48:
                continue
            a = self.match(file, dict(span, excerpt=left))
            b = self.match(file, dict(span, excerpt=right))
            if not a or not b or a["page"]+1 != b["page"]:
                continue
            pages = self.index.normalized_pages[file]
            trail = pages[a["page"]-1][a["text_end"]:]
            head = pages[b["page"]-1][:b["text_start"]]
            if (not head.strip() and (not trail.strip() or
                    "\n" in trail and trail.strip() == str(a["page"]) and not trail.split("\n",1)[0].strip())):
                candidates.append((a,b))
        return candidates[0] if len(candidates) == 1 else None

    def surrounding_text(self, file, span, binding):
        """Complete a clipped delimiter or bracket a short formula with exact same-line words."""
        if not binding or not span["file"].endswith(".tex"):
            return None
        raw = inside(self.index.view, span["file"]).read_text(encoding="utf-8")
        a,b = binding["start_offset"],binding["end_offset"]
        text = span["excerpt"]
        if raw[a:b] != text or "%" in raw[raw.rfind("\n",0,a)+1:b]:
            return None
        left,right = raw[raw.rfind("\n",0,a)+1:a],raw[b:b+96]
        prefix = suffix = ""
        if (text.count(r"\[") == text.count(r"\]")+1 and text.rstrip().endswith((".",",",";"))
                and (close := re.match(r"[ \t]*\n?[ \t]*\\\]", right))):
            suffix = close[0]
        elif (text.count(r"\begin{equation}") == 1 and r"\end{equation}" not in text and
              len(_LABEL.findall(text)) == 1 and _LABEL.search(text).end() == len(text.rstrip())
              and (close := re.match(r"[ \t]*\n?[ \t]*\\end\{equation\}",right))):
            suffix = close[0]
        elif (len(text) < 60 and re.fullmatch(r"\$[^$\n]*=[^$\n]+\$", text)
              and re.fullmatch(r"[ \t]*[A-Za-z]+(?:[ \t]+[A-Za-z]+){0,4}[ \t]+", left)
              and (words_after := re.match(r"[,;:]?[ \t]+[A-Za-z]+(?:[ \t]+[A-Za-z]+){0,4}(?=[.,:;!\n]|\Z)",right))):
            prefix, suffix = left, words_after[0]
        if not suffix or raw.count(prefix + text + suffix) != 1:
            return None
        match = self.match(file, dict(span, excerpt=prefix + text + suffix))
        if match:
            return {**match,"preceding_tex":prefix,"following_tex":suffix}

    def match(self, file, span, *, binding=None):
        if file not in self.index.normalized_pages or not span["file"].endswith(".tex"):
            return None
        name = span["file"]
        if name not in self.sources:
            raw = inside(self.index.view, name).read_text(encoding="utf-8")
            self.sources[name] = aliases(raw), Counter(_LABEL.findall(raw))
            self.bibliographies[name] = numeric_bibliography(raw)
        extra, seen = self.sources[name]
        numbers = {key: "(" + num + ")" for key, nums in self.labels.items() if len(nums) == 1 and seen[key] == 1
                   for num in nums if len(self.index.equation_tags[file].get(num, [])) == 1}
        origins = {}
        for key in sorted(set(_EQUATION_REF.findall(span["excerpt"]))):
            if seen[key]!=1 or self.labels.get(key):
                continue
            cache_key = name,file,key
            if cache_key not in self.display_origins:
                self.display_origins[cache_key] = self.display_origin(name,file,key,extra)
            if origin := self.display_origins[cache_key]:
                origins[key] = origin
                numbers[key] = origin["printed_tag"]
        source, refs = self.expand_refs(name, file, seen, span["excerpt"])
        parsed = rendered(source, numbers, extra, cited_prose=any(k.startswith("cite:") for k in refs))
        prefix = None
        if (not parsed and binding and len(source) < 60 and not refs
                and (r"\cong" in source or re.fullmatch(r"[A-Za-z ]+\$[^$]*=[^$]+\$", source))):
            # Short formulas need surrounding, source-bound prose to make a
            # distinctive whole. Never jump a macro, page break or comment.
            raw = inside(self.index.view, name).read_text(encoding="utf-8")
            position = binding["start_offset"]
            preceding = re.search(r"(?<=\s)([A-Za-z]+(?:[ ,.:;$A-Za-z0-9]*[.?!])\s+)\Z",
                                  raw[max(0, position-90):position])
            if preceding and not (preceding[1].count("$") % 2) and len(words(preceding[1])) >= 3:
                prefix = preceding[1]
                parsed = rendered(prefix + span["excerpt"], numbers, extra)
        if not parsed:
            return None
        token, tags = parsed
        if refs.keys() & tags.keys():
            return None
        tags.update(refs)
        if file not in self.pages:
            # A compact same-line ligature is a separate case from the
            # vertically stacked glyphs handled by equivalence_page.
            self.pages[file] = [equivalence_page(page.replace("∼=", "≅ ")) for page in self.index.normalized_pages[file]]
        for display in re.findall(r"\\\[.*?\\\]", span["excerpt"], flags=re.S):
            surface = rendered(display, numbers, extra)
            if len(words(display)) < 4 or surface and sum(text.count(surface[0]) for text, _ in self.pages[file]) > 1:
                return None
        matches = []
        aligned_labels = [key for match in _ALIGN.finditer(span["excerpt"]) for key in _LABEL.findall(match[0])]
        for page, (text, offsets) in enumerate(self.pages[file], 1):
            surface = self.index.normalized_pages[file][page - 1]
            for pos in re.finditer(r"(?=(" + re.escape(token) + r"))", text):
                a, b = offsets[pos.start(1)], offsets[pos.end(1)-1] + 1
                if any(not any(mark["page"] == page and a <= mark["text_start"] < mark["text_end"] <= b
                               for mark in self.index.equation_tags[file].get(tag_number(tags.get(key)),()))
                       for key in aligned_labels):
                    continue
                if ((a and token[0].isalnum() and surface[a-1].isalnum()) or
                        (b < len(surface) and token[-1].isalnum() and surface[b].isalnum())):
                    continue
                matches.append(dict(page=page, text_start=a, text_end=b, matched_text=surface[a:b],
                                    printed_tags=tags, page_text_sha256=self.index.text_sha256[file][page-1]))
                if prefix:
                    matches[-1]["preceding_tex"] = prefix
                if origins:
                    matches[-1]["equation_origins"] = origins
                if len(matches) > 1:
                    return None
        return matches[0] if matches else None
