"""Cheap, conservative TeX hints. No macro execution and no inferred mathematical judgments."""
from collections import Counter
from hashlib import sha256
from pathlib import PurePosixPath
import posixpath
import re

from ..core.contracts import digest
from ..core.files import inside

KINDS = dict(thm="theorem", lem="lemma", lemma="lemma", theorem="theorem", prop="proposition",
             proposition="proposition", cor="corollary", corollary="corollary", defn="definition",
             definition="definition", claim="claim", construction="construction")
ENV = re.compile(r"\\newtheorem(\*?)\s*\{([^{}]+)\}(?:\s*\[([^\]]*)\])?\s*\{([^{}]+)\}(?:\s*\[([^\]]*)\])?")
TOKEN = re.compile(r"\\(?:(?P<kind>begin|input|include|section|subsection|chapter)(?P<star>\*?)"
                   r"\s*(?:\[[^\]]*\]\s*)?\{(?P<body>[^{}]+)\}|(?P<appendix>appendix)\b)")
LABEL = re.compile(r"\\label\s*\{([^{}]+)\}")
REF = re.compile(r"\\(?:eqref|[cC]ref|autoref|ref|nameref)\*?\s*\{([^{}]+)\}")
PROOF = re.compile(r"\s*(?:\[([^\]]*)\])?(.*?)\\end\s*\{proof\}", re.S)


def _clean(text):
    return re.sub(r"(?<!\\)%[^\n]*|\\begin\{(verbatim|lstlisting|minted|comment)\}.*?\\end\{\1\}",
                  lambda m: re.sub(r"[^\n]", " ", m[0]), text, flags=re.S)


def _span(file, raw, start, end):
    exact = raw[start:end]
    return {"file": file, "start_line": raw.count("\n", 0, start)+1, "end_line": raw.count("\n", 0, end)+1,
            "start_char": start, "end_char": end, "excerpt": exact, "sha256": sha256(exact.encode()).hexdigest()}


def _events(files, entry, unresolved):
    seen = set()
    def expand(name):
        if name in seen:
            unresolved.append({"file": name, "reason": "repeated_input"})
            return
        seen.add(name)
        for event in TOKEN.finditer(files[name][1]):
            if event["kind"] not in {"include", "input"}:
                yield name, event
                continue
            key = event["body"].strip()
            if not key.endswith(".tex"):
                key += ".tex"
            matches = {posixpath.normpath(str(PurePosixPath(n).parent / key))
                       for n in (entry or name, name)} & files.keys()
            if len(matches) == 1:
                yield from expand(next(iter(matches)))
            else:
                unresolved.append({"file": name, "reason": "input", "reference": key})
    if entry in files:
        yield from expand(entry)
    for name in files:
        if name not in seen:
            if entry in files:
                unresolved.append({"file": name, "reason": "unlinked_tex"})
            yield from expand(name)


class Counters:
    """Support amsthm's standard section/shared counters. Never assert that a guess is printed."""
    def __init__(self, texts):
        self.counters = Counter()
        self.groups, self.parents, self.envs = {}, {}, dict(KINDS)
        self.trusted = True
        self.appendix = False
        self.location = ""
        for text in texts:
            if re.search(r"\\(?:setcounter|addtocounter|counterwithin|numberwithin|swapnumbers)\b(?!\s*\{(?:equation|page)\})|"
                         r"\\renewcommand\s*\{?\\the(?:section|chapter|theorem|lemma)", text):
                self.trusted = False
            for star, key, shared, title, parent in ENV.findall(text):
                if title.lower() in KINDS:
                    self.envs[key] = KINDS[title.lower()]
                self.groups[key] = None if star else shared or key
                if not shared:
                    self.parents[key] = parent

    def heading(self, kind, title, star):
        if kind == "appendix":
            self.appendix = True
            self.counters.clear()
            return
        self.location = title
        if not star:
            self.counters[kind] += 1
            resets = {"chapter": ["section","subsection"], "section": ["subsection"], "subsection": []}[kind]
            for key in resets:
                self.counters[key] = 0
            for group, parent in self.parents.items():
                if parent in [kind, *resets]:
                    self.counters[group] = 0

    def number(self, env):
        key = self.groups.get(env)
        if not key or key not in self.parents:
            return None
        self.counters[key] += 1
        parent = self.parents[key]
        if not self.trusted or parent not in {"", "chapter", "section", "subsection"}:
            return None
        parts = []
        if parent:
            if self.counters["chapter"]:
                parts.append(self.counters["chapter"])
            if parent in {"section", "subsection"}:
                parts.append(self.counters["section"])
            if parent == "subsection":
                parts.append(self.counters[parent])
            if not parts or not all(parts):
                return None
            if self.appendix:
                parts[0] = chr(64+parts[0]) if parts[0] <= 26 else "?"
        return ".".join(map(str, [*parts, self.counters[key]]))


def scan(root, manifest, entry=None):
    files, texts = {}, []
    for name in sorted(manifest["files"]):
        if name.endswith((".tex", ".sty", ".cls")):
            raw = inside(root, name).read_bytes().decode(errors="replace")
            clean = _clean(raw)
            texts.append(clean)
            if name.endswith(".tex"):
                files[name] = raw, clean
    counters = Counters(texts)
    occurrences = Counter(t for _, clean in files.values() for t in LABEL.findall(clean))
    nodes, labels, unresolved, uses, proofs = [], {}, [], [], []
    for name, event in _events(files, entry, unresolved):
        raw, clean = files[name]
        env = event["body"]
        if event["kind"] != "begin":
            counters.heading(event["kind"] or "appendix", env, event["star"])
            continue
        if env == "proof":
            proof = PROOF.match(clean, event.end())
            if proof:
                # An explicit reference takes precedence over an adjacent statement.
                targets = REF.findall(proof[1] or "")
                adjacent = next((n for n in reversed(nodes) if n["source"]["file"] == name
                                 and n["source"]["end_char"] <= event.start()
                                 and not clean[n["source"]["end_char"]:event.start()].strip()), None)
                proofs.append((targets, adjacent, _span(name,raw,event.start(),proof.end()),proof[2]))
            else:
                unresolved.append({"file": name, "reason": "unclosed_proof"})
            continue
        number = counters.number(env)
        kind = counters.envs.get(env.rstrip("*"))
        if not kind:
            continue
        close = re.compile(r"\\end\s*\{" + re.escape(env) + r"\}").search(clean, event.end())
        if not close:
            unresolved.append({"file":name, "line":clean.count("\n",0,event.start())+1, "reason":"unclosed"})
            continue
        source = _span(name,raw,event.start(),close.end())
        statement = clean[event.end():close.start()]
        tags = LABEL.findall(statement)
        tag = tags[0] if tags else None
        stable = bool(tag and occurrences[tag] == 1)
        key = "g0-" + digest(["tex",tag] if stable else [name,event.start(),env])[:20]
        node = {"id":key,"kind":kind,"label":tag or f"{name} L{source['start_line']}",
                "tex_label":tag,"printed_number":number,"number_basis":"tex_hint" if number else None,
                "origin":"numbered" if number or (tag and not env.endswith("*")) else "inline",
                "source":source, "main_result":False,"section":counters.location or name,
                "statement_dependencies":[], "proof_dependencies":[], "context_dependencies":[],
                "proof_steps":[], "required_checks":[], "provisional":True, "sources":[], "scope_role":"target",
                "proof_source":None, "ordinal":len(nodes)+1}
        nodes.append(node)
        if stable:
            labels[tag] = node
        elif tag:
            unresolved.append({"node":key,"reason":"duplicate_label","reference":tag})
        uses.append((node,"statement",statement))
    for targets, adjacent, span, body in proofs:
        node = labels.get(targets[0]) if len(targets)==1 else None if targets else adjacent
        if node is None or node["proof_source"] is not None:
            unresolved.append({"file":span["file"],"line":span["start_line"],"reason":"ambiguous_proof",
                               "references":targets})
            continue
        node["proof_source"] = span
        uses.append((node,"proof",body))
    for node, role, passage in uses:
        for group in REF.findall(passage):
            for target in map(str.strip, group.split(",")):
                found = labels.get(target)
                if not found or found is node:
                    unresolved.append({"node":node["id"], "role":role, "reference":target})
                elif found["id"] not in node[role+"_dependencies"]:
                    node[role+"_dependencies"].append(found["id"])
    return nodes, unresolved
