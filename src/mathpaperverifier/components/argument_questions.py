"""Source-side prompts for distinctions the registry cannot decide mechanically.

Only manuscript text, the author's own local claims and typed inputs enter here.
Never propose a new mathematical edge based on vocabulary or proximity.
"""
from collections import defaultdict
import re

PROMPTS = {
    "quantity": "Does the goal preserve the exact number or uniqueness, separately from a limiting case?",
    "qualification": "Is a non-requirement or exclusion stated and checked in the right model?",
    "cost_scope": "Which input is promised, supplied or verified? Separate their costs and model risks.",
    "set_boundary": "For the separately defined sets check overlap, coverage and the relation used for membership.",
    "hypotheses": "Are leading assumptions explicit in the statement checks, distinct from the constructed data?",
    "example": "Is this an application of the preceding result? Check the final conclusion as well as its premises.",
    "notation": "Is the adjacent translation of notation part of the definition? Check each identification.",
    "assertion": "Does this background reference actually justify an asserted implication? Locate the direction.",
    "definition_use": "Does this proof citation also supply the predicate of a statement? Check both roles.",
    "proof_use": "Does the statement reference also supply a construction in the consuming proof?",
    "compound": "Are the successive outputs independently checked, including construction and properties?",
    "display": "Is the exact intermediate displayed computation checked as well as the consequence?",
    "algorithm": "Check the update when a candidate is encountered separately from persistence and cost.",
    "completeness": "Check general completeness separately from membership, restricted hardness or a reduction.",
    "law": "Where is the named law supplied to this inference? Check the premises and local permissions.",
    "predicate": "Is the verification predicate established earlier actually used in accepting witnesses?",
    "prior": "Which previous calculations does this step reuse? Check the link to the producing inference.",
    "component": "Does this step use the nested table or construction directly? Locate the relevant case.",
    "formula": "Does the cited definition supply the claimed implication? Separate notation from its proof.",
    "producer": "Is the statement sufficient, or is an object built inside the proof used here?",
    "specialization": "The extra evidence spans the citation and the consumer. Can it isolate the substitution?",
    "dual": "Check the transported predicate, swapped domains and hypotheses separately from the original.",
    "continuation": "Compare the primary proof with the supplementary steps and the end of the sentence.",
}


def has(pattern, text):
    return re.search(pattern, text, re.I) is not None


def compact(text):
    return " ".join(text.split())


def scan(inventory, lines):
    """One cue per rule per consumer. Each cue is anchored, never a verdict."""
    nodes = {n["id"]: n for n in inventory["nodes"]}
    premises = {p["id"]: p for p in inventory["premises"]}
    refs = defaultdict(list)
    for r in inventory["references"]:
        refs[r["node"]].append(r)
    previous = {}
    for n in sorted(nodes.values(), key=lambda n:n["source"]["start_line"]):
        nid = n["id"]
        src = n["source"]
        file, last = src["file"], src["end_line"]
        following = lines(file)[last:last+1]
        tail = compact(" ".join(following))
        raw = compact(src["excerpt"])
        clauses = n["clauses"]
        summaries = [compact(c["claim"]) for c in clauses]
        proof = n.get("proof_source")
        flags = []
        seen = set()
        def ask(rule, span, step=None, *, compare=(), end=None):
            key = (rule, step, span["file"], span["start_line"], end or span["end_line"])
            if key not in seen:
                flags.append(dict(rule=rule, step=step, file=span["file"], lines=list(key[3:]),
                                  **({"compare":list(compare)} if compare else {})))
                seen.add(key)

        for c, text in zip(clauses, summaries):
            span = c["source"]
            words = compact(span["excerpt"])
            if has(r"\b(?:precisely|exactly) (?:one|two|three)\b", words) and not has(
                    r"\b(?:exactly|precisely|unique|only one)\b|=\s*[123]\b", text):
                ask("quantity",span)
            if (has(r"\.\s+(?:their|its|the resulting|both)\b", words)
                    and has(r"\b(?:and|also)\b", text)):
                ask("compound",span)

        if n["kind"]=="definition":
            if not n["risks"] and raw.count(r"\{") >= 2 and has(r"\\(?:cup|cap)\b",raw):
                ask("set_boundary",src)
            if has(r"\b(?:need not|does not require|not necessarily|may be proper)\b",tail) and not has(
                    r"\b(?:need not|proper|not necessarily|exhaust|not require)\b", " ".join(summaries)):
                ask("qualification",src,end=last+1)
            if has(r"^(?:here|where|in this notation)\b.*\b(?:exactly|correspond|denote|stand for)\b",tail):
                ask("notation",src,end=last+1)

        if has(r"\b(?:cost|bound|time|complexity)\b",raw) and has(
                r"\b(?:does not include|not counted|excluding|excludes? (?:the )?(?:cost|time|validation))\b",raw):
            ask("cost_scope",src)
        if (len(clauses)>1 and has(r"\b(?:suppose|assume|provided that)\b",raw)
                and all(c["source"]["file"]==file for c in clauses)):
            first = min(c["source"]["start_line"] for c in clauses)
            if first-src["start_line"] >= 3 and has(r"\b(?:suppose|assume|provided that)\b",
                                                    " ".join(lines(file)[src["start_line"]-1:first-1])):
                ask("hypotheses",src,end=first-1)
        former = previous.get(file)
        if former and has(r"^(?:for example|for instance|as an application)\b",raw):
            prior = former.get("proof_source") or former["source"]
            if (prior["file"]==file and 0 < src["start_line"]-prior["end_line"] <= 3 and
                    former["id"] not in n["proof_dependencies"]):
                ask("example",src,compare=[former["id"]])
        if n["kind"] in {"theorem","lemma","corollary","proposition"}:
            previous[file] = n
        if has(r"(?:\}|[a-zA-Z]|\$)[\s~]*-complete\b",raw) and not has(
                r"(?:-complete\b|\bcompleteness\b)", " ".join(summaries)):
            ask("completeness",src)
        if proof:
            supplements = [s["source"] for s in n["proof_steps"] if s["source"]["file"]==proof["file"]
                           and s["source"]["end_line"]>proof["end_line"]]
            if supplements:
                final=max(supplements,key=lambda s:s["end_line"])
                more=lines(final["file"])[final["end_line"]:final["end_line"]+1]
                if (has(r"[a-z]$",final["excerpt"].rstrip()) and more
                        and re.match(r"^\s*[a-z]",more[0])):
                    ask("continuation",proof,end=final["end_line"]+1)
        for r in refs[nid]:
            loc, target = r["source"], r.get("resolved_node")
            before=compact(" ".join(lines(loc["file"])[max(0,loc["start_line"]-2):loc["end_line"]]))
            if r["role"]=="background" and target and has(r"\b(?:implies|as we prove|as proved|follows from)\b",before):
                ask("assertion",loc,compare=[target])
            if (r["role"]=="proof" and r.get("use") and
                    has(r"\b(?:definition|predicate|defined|terminology|class condition)\b",loc["excerpt"]+" "+r["reason"])):
                ask("definition_use",loc,compare=[r["use"]])
        goals = defaultdict(list)
        for c in n["required_checks"]:
            goals[c.get("step")].append(c)
        for i,s in enumerate(n["proof_steps"]):
            sid, loc = s["id"], s["source"]
            text = compact(loc["excerpt"])
            local = goals[sid]
            target_text = " ".join(c["claim"] for c in local)
            ps = [premises[k] for k in s["premises"] if k in premises]
            used = {d for p in ps for d in p["dependencies"]}
            prior = [p for p in ps if p["kind"]=="earlier_result" and p.get("step")]
            if len(local)==1:
                if (has(r"\\(?:bigcup|bigcap|sum|prod|det)\b",text) and has(r"\\begin\{(?:array|tabular)",text)
                        and not has(r"\b(?:exact|union|entries|columns|intersection|sum|product)\b",target_text)):
                    ask("display",loc,sid)
                if has(r"\b(?:replacing|replace|update|updating)\b",text) and has(
                        r"\b(?:remains?|preserves?|invariant)\b",text) and not has(
                        r"\b(?:update|replac\w*|select\w*)\b",target_text):
                    ask("algorithm",loc,sid)
                if (has(r"\.\s+(?:restricting|this (?:map|function|operation)|the (?:restriction|resulting)|"
                        r"these (?:choices|maps|functions|operations)|the [a-z]+ (?:identities|conditions|equations))\b",text) and len(re.findall(r"\.\s+[A-Z]",text)) >= 2):
                    ask("compound",loc,sid)
                if has(r"(?:\}|[a-zA-Z]|\$)[\s~]*-complete\b",text) and not has(r"(?:-complete\b|\bcompleteness\b)",target_text):
                    ask("completeness",loc,sid)
            if has(r"\b(?:reversing|dualiz\w*|order.dual)\b",text) and has(
                    r"\b(?:dual|exchange\w*|swap\w*)\b",s["claim"]+" "+target_text):
                ask("dual",loc,sid)
            if i and not prior:
                if has(r"\b(?:already computed|computed earlier|previously obtained|previous calculation)\b",text):
                    ask("prior",loc,sid)
                if has(r"\b(?:encoding|certificate|accepting|witnesses)\b",text) and has(
                        r"\b(?:test|check|verif)\w*", " ".join(k["claim"] for k in n["proof_steps"][:i])):
                    ask("predicate",loc,sid)
            def laws(phrase):
                return {k.lower() for k in re.findall(r"\b(antisymmetr|reflexiv|cancellativ)\w*\b",phrase,re.I)}
            missing = laws(s["claim"])-laws(" ".join(p["claim"] for p in ps))
            if missing:
                ask("law",loc,sid)
            nested = set()
            for d in used:
                origin=nodes.get(d)
                if not origin or origin["kind"]!="construction":
                    continue
                for sub in origin["statement_dependencies"]:
                    part=nodes.get(sub)
                    if (part and part["kind"]=="construction" and sub not in used and sub!=nid and
                            (has(r"\b(?:evaluat\w*|costs?|time)\b",text)
                             or (has(r"\\(?:caption|begin\{tabular)",part["source"]["excerpt"])
                                 and len(used)==1 and not prior and len(local)==1)
                             or any(r["resolved_node"]==sub and r["source"]["file"]==loc["file"]
                                    and loc["start_line"]<=r["source"]["start_line"]<=loc["end_line"]
                                    for r in refs[nid]))):
                        nested.add(sub)
            if nested:
                ask("component",loc,sid,compare=sorted(nested))
            for p in ps:
                origin = p["source"]
                if p["kind"]=="definition" and has(r"\\(?:eqref|ref)\{",origin["excerpt"]) and has(
                        r"\b(?:theorem|necessity|sufficiency|implication)\b",p["claim"]):
                    ask("formula",loc,sid,compare=[p["id"]])
                if p["kind"]=="earlier_result" and not p.get("step") and p["dependencies"] and not p.get("supporting_sources"):
                    if has(r"\b(?:same|specific|actual|particular|positive) (?:\w+ )?(?:construction|map|evaluation|witness|decoder)\w*\b",p["claim"]):
                        ask("producer",loc,sid,compare=[p["id"]])
                    for r in refs[nid]:
                        if (r["role"]=="statement" and r["resolved_node"] in p["dependencies"]
                                and r["source"]["file"]==loc["file"]
                                and loc["start_line"]<=r["source"]["start_line"]<=loc["end_line"]):
                            ask("proof_use",r["source"],sid,compare=[p["id"]])
                for e in p.get("supporting_sources",[]):
                    b = e["source"]
                    if (e["role"]=="specialization" and origin["file"]==b["file"]==loc["file"] and
                            b["start_line"]<=origin["start_line"]<=origin["end_line"]<loc["start_line"]
                            and b["end_line"]>=loc["end_line"]):
                        ask("specialization",loc,sid,compare=[p["id"]])
        if flags:
            yield nid, flags
