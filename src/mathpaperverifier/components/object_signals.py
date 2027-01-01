"""Decide whether a legacy *suggestion* has enough local evidence to ask.

Only author navigation passes through this module. Keep every weaker signal,
its original location and the reason separately. Never trim input facts,
review assignments, permission discrepancies or findings.
"""
import re

from .argument_questions import has


def touched(a, b):
    return a["file"] == b["file"] and max(a["start_line"], b["start_line"]) <= min(a["end_line"], b["end_line"])


def contextual(row, n, nodes, facts, by_check, names, other, refs, lines):
    """Return a reason to keep this item as context only, or None to ask."""
    rule = row["rule"]
    steps = {x["id"]: x for x in n["proof_steps"]}
    step = steps.get(row["step"])
    claims = [c for c in n["clauses"] if c["id"] in row["parts"]]
    cited = [nodes[d] for d in row["related"] if d in nodes]
    local = [c for c in by_check.values() if step and c.get("step") == step["id"]]
    if rule in {"term","only_check"} and len(cited)==1 and claims and "roles" in claims[0]:
        roles=claims[0]["roles"]
        target=cited[0]["id"]
        if target in roles["check_only"]:
            return "Explicit local-only aid at this check. Confirm the method independently."
        if any(v["target"]==target for v in roles["via"]):
            return "Explicit route through a direct declaration input. Confirm sufficiency independently."
        if target in roles["background"] and target not in by_check[claims[0]["check"]]["allowed_dependencies"]:
            return "Recorded reading context in surrounding prose."
        # A nearby noun alone must not reactivate an already weak cue.
        # Keep an unclassified local permission visible for inspection.
        if rule=="only_check":
            return None
    if rule == "term" and len(cited) == 1 and claims:
        target = cited[0]["id"]
        name = names.get(target)
        if not name:
            return
        claim = " ".join(c["claim"] for c in claims)
        direct = any(target in by_check.get(c.get("check"), {}).get("allowed_dependencies", ()) for c in claims)
        in_claim = re.search(r"(?<![\w-])" + re.escape(name) + r"s?(?![\w-])", claim, re.I)
        if not direct and not in_claim:
            return "Term in surrounding prose only, without a matching claim or local permission."
        if (not direct and not any(has(r"\b"+re.escape(name)+r"s?\b", c["source"]["excerpt"]) for c in claims)
                and has(r"\b"+re.escape(name)+r" (?:family|instances?|examples?)\b", claim)
                and any(target in nodes.get(k, {}).get("statement_dependencies", ()) for k in n["statement_dependencies"])):
            return "Family qualifier supplied through an existing statement input."
    if rule == "only_check" and claims and len(cited) == 1:
        # Distinguish a verification method from the assertion it verifies.
        meth = re.split(r"\b(?:as verified by|as checked by|using the test of)\b", claims[0]["claim"], flags=re.I)
        if len(meth) == 2:
            words = set(re.findall(r"[a-z]{5,}", cited[0]["label"].lower()))
            def tokens(t):
                return set(re.findall(r"[a-z]{5,}", t.lower())) - {"direct","given","every","under","using","other"}
            if words & tokens(meth[1]) and not words & tokens(meth[0]):
                return "Only the separately named verification method mentions this object."
        if (has(r"\b(?:cost|time|bound|runtime)\b", claims[0]["claim"])
                and has(r"\b(?:separate|exclud\w*|does not include)\b", claims[0]["claim"])
                and cited[0]["id"] not in n["proof_dependencies"]
                and has(r"\b(?:validation|validating|verification)\b", claims[0]["claim"])
                and not any(cited[0]["id"] in nodes.get(k,{}).get("statement_dependencies",())
                            for k in n["statement_dependencies"])):
            return "Permission for a separate validation task outside the stated cost."
    if rule == "only_edge" and len(cited) == 1:
        # A long definition label can be ineligible for automatic term matching.
        # A literally stated subtype is positive evidence for its parent type.
        name = cited[0]["label"].split(" and ")[0].strip()
        if len(name) >= 5 and any(
                k in nodes and cited[0]["id"] in nodes[k]["statement_dependencies"]
                and nodes[k]["label"].lower().endswith(" "+name.lower())
                and any(has(r"\b"+re.escape(nodes[k]["label"])+r"\b", c["claim"]) for c in n["clauses"])
                for k in n["statement_dependencies"]):
            return "A declared subtype literally occurs in the claim and imports this type."
    if rule == "header":
        src = n["source"]
        prev = lines(src["file"])[max(0,src["start_line"]-2):src["start_line"]-1]
        if (prev and prev[0].strip() == r"\end{equation}" and r"\begin{equation}" in src["excerpt"]
                and any(s["role"] in ("context","condition") and s["span"]["file"] == src["file"]
                        and s["span"]["end_line"] < src["start_line"] for s in n.get("sources",[]))):
            return "Parallel displayed equations with an earlier context already bound."
    if rule == "scope" and row["level"] == "inspect":
        if any(q["rule"] == "scope" and q["level"] == "check" for q in other):
            return "A more specific question already points to the local restriction."
        if (any(has(r"\bdecision\b", c["claim"]) for c in n["clauses"])
                and any(has(r"\b(?:counted|count|counting)\b", c["claim"])
                        and has(r"\bsupplied\b", c["claim"]) for c in n["clauses"])):
            return "The supplied input and the counted solutions have separate clauses."
    if rule == "existence":
        for risk in n["risks"]:
            for name in risk["checks"]:
                g = by_check.get(name, {})
                if (g.get("kind") == "construction" and touched(g["source"],n["source"])
                        and has(r"\b(?:may differ|can differ|need not (?:equal|coincide))\b",g["claim"])
                        and has(r"\bsame\b",g["claim"])):
                    return "A dedicated construction check already asks about changing the witness."
    if rule in ("strength", "chain"):
        literal = [c for c in n["clauses"] if c.get("check") in by_check
                   and has(r"\b(?:allow\w*|may|can)\b.{0,60}\bcoincid\w*", c["claim"])]
        separate = [c for c in n["clauses"] if c.get("check") in by_check
                    and has(r"\b(?:extra hypothesis|additional assumption)\b",c["claim"])]
        if literal and separate:
            if rule == "strength" and claims and all(c in separate for c in claims):
                return "A distinct clause explicitly quarantines the stronger assumption."
            if rule == "chain" and any(g["kind"] == "representative_instance" and
                    has(r"\bliteral\b",g["claim"]) for g in by_check.values()):
                return "Literal and strengthened premises plus a separate boundary test are registered."
    if not step:
        return
    src = step["source"]
    proof = " ".join([step["claim"], *(u["purpose"] for u in step.get("input_uses", ()))])
    if rule == "overlap" and not has(r"\b(?:overlap|well.defined|common cell|branches|formulas?|pieces?|cases?)\b",proof):
        if has(r"\b(?:overlap|well.defined|common cell|branches|pieces?)\b",src["excerpt"]):
            return
        if has(r"\bagree at\b",proof) and not has(r"\b(?:identity|neutral\w*|absor\w*)\b", proof):
            return "Agreement in this step and the law in a different goal have no shared branch evidence."
    if rule == "comparable":
        for g in by_check.values():
            other_step = steps.get(g.get("step"))
            if not other_step or not touched(src, other_step["source"]) or not touched(src,g["source"]):
                continue
            if (has(r"\bgreatest lower\b",g["claim"]) and has(r"\bleast upper\b",g["claim"])
                    and has(r"\b(?:equal|reflexiv)\w*",g["claim"])
                    and has(r"\b(?:comparable|common lower|greatest lower)\b", other_step["claim"])):
                return "An overlapping inference has a separate two-sided extrema goal including equality."
    if rule == "origin":
        if (cited and all(r"\begin{tabular" in c["source"]["excerpt"] for c in cited)
                and all(has(r"\b(?:bound|cost|time|runtime)\b",facts[k]["claim"]) for k in row["parts"])
                and has(r"\b(?:bound|cost|time|runtime)\b",proof)
                and not has(r"\b(?:piecewise|particular|specific|substitut\w*|extract\w*|select\w*|(?:this|the|given) witness)\b",
                            proof+" "+src["excerpt"])):
            return "Numerical cost read from a table, without a particular output being selected."
    if rule == "reduction":
        if (has(r"\b(?:involution|inverse transformation)\b",proof)
                and not has(r"\b(?:instance|reduction|structural|restriction|hypotheses|complete\w*)\b",
                            proof+" "+src["excerpt"])):
            return "A general inverse calculation has no evidence of using this particular input instance."
    if rule == "nested":
        # A broad vocabulary match or a two-hop edge alone says nothing about
        # the row consulted. Preserve explicit lookups, transport of relations
        # and exhaustive tests of images, even in an older untyped registry.
        text = " ".join([src["excerpt"], proof, *(g["claim"] for g in local),
                         *(facts[k]["claim"] for k in step["premises"] if k in facts and not facts[k].get("step"))])
        # A cited table in this passage outweighs a declared indirect path.
        if any(r["target"] in {d.get("tex_label") for d in cited} and touched(src,r["source"])
               for r in refs):
            return
        if has(r"\b(?:table|row|column|lookup|incidence|incident|cross.block|homomorph\w*|preserv\w*|"
               r"respects?|image[s]? of|successor images?|predecessor images?|monoton\w*|increasing)\b",text):
            return
        if any(has(r"\b(?:table|row|lookup|column)\b", u["subject"]) for u in step.get("input_uses", ())):
            return
        return "The table is an indirect input. No row, lookup or transport is located at this step."


def triage(rows, n, nodes, facts, checks, names, refs, lines):
    """Evaluate individual causes before grouping. No data from earlier reviews."""
    active, background = [], []
    name_by_id = {k:name for name,k in names.items()}
    for row in rows:
        reason = contextual(row, n, nodes, facts, checks, name_by_id, rows, refs, lines)
        if reason:
            background.append(dict(row, reason=reason))
        else:
            active.append(row)
    return active, background
