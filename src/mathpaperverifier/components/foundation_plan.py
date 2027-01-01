"""Source-bound planning cues only. Nothing here declares an obligation proved."""
import re

from ..core.contracts import digest
from ..core.files import inside

CUES = {
    "complexity": (r"polynomial[- ]time|(?:co)?NP[- ](?:hard|complete)|\\#P\b|Turing reductions?|bit complexity",
        "Choose explicit encodings, machine or cost model, size and runtime bounds and witness semantics. "
        "For counting, prove multiplicities and the reduction type. Constructive correctness alone is insufficient."),
    "effectivity": (r"computab(?:ility|le)|decidability|undecidable|primitive recursive",
        "Separate classical existence from effective construction. Fix the representation and termination argument."),
    "measure": (r"almost (?:surely|everywhere)|measurab(?:le|ility)|integrab(?:le|ility)",
        "Locate the measure spaces, measurability and integrability side conditions before using limit or integral rules."),
    "quotient": (r"well[- ]defined|quotient (?:space|map|group)|equivalence class",
        "Locate representatives and prove independence and compatibility before lifting operations."),
}


def plan(view, name, sections):
    from .lean import source_display_tool
    text = inside(view, name).read_text(encoding="utf-8")
    clean = source_display_tool().tex_without_comments(text).splitlines()
    raw = text.splitlines()
    first = next((i for i,line in enumerate(clean) if r"\begin{document}" in line), 0)
    rows = []
    for kind,(pattern,prompt) in CUES.items():
        hits = {}
        count = 0
        for i,line in enumerate(clean, 1):
            if i <= first or not re.search(pattern, line, re.I):
                continue
            count += 1
            owner = next((s["lean_file"] for s in reversed(sections) if s["source"]["start_line"] <= i), None)
            hits.setdefault(owner, {"file":name,"line":i,"line_sha256":digest(raw[i-1]),"module":owner})
        if hits:
            rows.append({"topic":kind,"inspect":prompt,"occurrences":count,"first_by_module":list(hits.values())})
    return sorted(rows, key=lambda row:-len(row["first_by_module"]))
