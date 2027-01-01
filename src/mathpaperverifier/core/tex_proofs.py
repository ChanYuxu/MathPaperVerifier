"""Literal named TeX proof boundaries. No interpretation of an argument."""
from collections import defaultdict
from dataclasses import dataclass
import re

from .contracts import ContractError, require
from .files import inside
from .source import passage_identity


_MARK = re.compile(r"(?<!\\)\\(begin|end)\s*\{proof\*?\}")
_TITLE = re.compile(
    r"\s*\[\s*Proof\s+of\s+(?:(?:Theorem|Lemma|Proposition|Corollary|Claim)[ \t~]+)?"
    r"\\(?:ref|autoref|cref|Cref)\s*\{\s*([^,{}\s]+)\s*\}\s*\.?\s*\]", re.I)
_LABEL = re.compile(r"(?<!\\)\\label\s*\{\s*([^{}\s]+)\s*\}")
_OPAQUE = re.compile(r"\\(?:verb\b|begin\s*\{(?:comment|verbatim|lstlisting|minted)\})")


@dataclass(frozen=True)
class NamedProof:
    file: str
    start: int
    end: int
    body_start: int
    body_end: int
    start_line: int
    end_line: int

    def location(self):
        return {"file": self.file, "start_line": self.start_line, "end_line": self.end_line}


def proof_windows(lines):
    """One-based literal proof ranges for navigation, never an assertion of coverage."""
    stack, ranges = [], []
    for number, line in enumerate(lines, 1):
        for marker in _MARK.finditer(line):
            if marker[1] == "begin":
                stack.append(number)
            elif stack:
                start = stack.pop()
                if not stack:
                    ranges.append([start, number])
    return ranges


def named_proofs(view):
    """Only a unique literal label and a single, complete, non-nested proof."""
    labels, proofs = defaultdict(list), defaultdict(list)
    for path in sorted(view.rglob("*.tex")):
        name = path.relative_to(view).as_posix()
        text = re.sub(r"(?m)(?<!\\)((?:\\\\)*)%[^\n]*",
                      lambda m: m[1] + " " * (len(m[0])-len(m[1])), inside(view,name).read_text())
        for label in _LABEL.finditer(text):
            labels[label[1]].append((name,label.start(),label.end()))
        if _OPAQUE.search(text):
            continue
        markers = list(_MARK.finditer(text))
        depth = 0
        for i, marker in enumerate(markers):
            if marker[1] == "end":
                depth -= 1
                continue
            depth += 1
            title = _TITLE.match(text,marker.end())
            if not title:
                continue
            target = title[1]
            proofs[target].append(None)
            if (depth != 1 or i+1 == len(markers) or markers[i+1][1] != "end"
                    or marker[0] != r"\begin{proof}" or markers[i+1][0] != r"\end{proof}"):
                continue
            closing = markers[i+1]
            body = text[title.end():closing.start()]
            if not body.strip() or re.search(r"\\(?:input|include|subfile)\b",body):
                continue
            proofs[target][-1] = NamedProof(
                name,marker.start(),closing.end(),title.end()+len(body)-len(body.lstrip()),
                title.end()+len(body.rstrip()),text.count("\n",0,marker.start())+1,
                text.count("\n",0,closing.end())+1)
    return {key:(labels[key][0],rows[0]) for key, rows in proofs.items()
            if len(rows) == len(labels[key]) == 1 and rows[0] is not None}


def named_proof_gaps(candidate, view):
    """Reject a fragment of the named primary proof even if other items cover it."""
    targets = [n for n in candidate.get("nodes",[]) if n.get("scope_role") == "target"
               and n.get("proof_source") and n.get("tex_label") and n.get("source")]
    if not targets:
        return []
    index, gaps = named_proofs(view), []
    for item in targets:
        label = item["tex_label"]
        if label not in index:
            continue
        (name, a, b), proof = index[label]
        current = item["proof_source"]
        try:
            file, start, end = passage_identity(item["source"],view)
            paper, left, right = passage_identity(current,view)
        except (FileNotFoundError, ContractError):
            # General binding diagnostics handle malformed source locators.
            continue
        if (name == file and start <= a < b <= end and paper == proof.file
                and proof.start <= left < right <= proof.end
                and (left > proof.body_start or right < proof.body_end)):
            gaps.append({"node":item["id"],"label":label,"expected":proof.location(),
                         "actual":{k:current[k] for k in ("file","start_line","end_line")}})
    return gaps


def require_named_proofs(candidate,view):
    gaps = named_proof_gaps(candidate,view)
    require(not gaps, "Keep the complete argument in the named primary TeX proof. "
            "Bind its references and preserve its individual step locators. " +
            " | ".join(f"{g['node']} {g['label']} {g['expected']['file']}:"
                       f"{g['expected']['start_line']}-{g['expected']['end_line']}"
                       for g in gaps))
