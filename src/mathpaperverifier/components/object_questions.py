"""Source-only diagnostics. A structural difference can be intentional.

Small, named checks for common proof obligations. English and TeX cues are
advisory. No stored case IDs, reviewer decisions or implicit edge insertion.
"""
import re
from .argument_questions import compact, has

QUESTIONS = {
 "output": "This construction promises a defined predicate in its verification. Is it also part of the output specification?",
 "bridge": "Which two definitions identify these sets? Prove each inclusion before applying the stated criterion.",
 "occurrence_path": "This exact proof reference names a target carried only indirectly at its recorded premise. Check the stated purpose and route at this goal.",
 "permission": "This premise names an input outside every local goal. Is it consumed here, at a different step, or only in the statement?",
 "role_conflict": "Reconcile the recorded role with this claim or exact reference. A check permission or an indirect path alone cannot settle it.",
 "term": "The clause names a defined object absent from statement inputs. Check the predicate, including output type, separately from its proof.",
 "only_check": "The definition is permitted in a local assertion check. Is it also needed to state that assertion?",
 "only_edge": "What exact clause requires this input? Check for confusion with a stronger predicate, risk check or background.",
 "role": "Does the cited formula define the quantified class as well as supply proof evaluations? Keep the roles distinct.",
 "origin": "The use needs a particular object. Which producing inferences supply it? Retain the printed citation and separate its statement from the construction.",
 "transfer": "Does the displayed formula merely define the object? Locate the argument transporting its laws to this application.",
 "prior": "Is the cited table consulted again, or is the needed result already supplied by this earlier inference?",
 "nested": "Does the case analysis use a particular row of the nested table? Identify the row and check its local permission.",
 "row": "Does this row supply the comparison being interpreted here? Separate the row from proofs of its entries.",
 "model": "Which prior carrier, direct relations, bounds and computed subsets force the comparison or the image here?",
 "inverse": "Which earlier output proves the other composite? Check both directions, not just construction of the inverse.",
 "temporary": "Is the temporary law used to derive a contradiction explicit? What makes the two resulting elements unequal?",
 "strict": "Does this arrow denote a strict step? Check equality cases separately against the relation definition.",
 "bounds": "Which universal extremal comparisons justify discarding these source or target cases?",
 "exact": "The source defines a set by equality. Does the local claim give the converse membership implication?",
 "chain": "Can two named members of this finite chain coincide? Distinguish a printed list from an explicit cardinality and test the separate formulas.",
 "strength": "Does this component add distinctness or strict inequalities absent from its own statement? Separate literal and corrected versions.",
 "branch": "Which strict transitions and size factors survive coincident entries? Check this branch independently of the general formula.",
 "domain": "The argument differs from the declared domain. Where is the inclusion or well-typedness of this image established?",
 "overlap": "Are coincident branch outputs on the overlap checked independently of a general identity or absorption law?",
 "symmetry": "Is symmetric completion of the entire table checked separately from its mixed entries or identity law?",
 "header": "Does this definition inherit assumptions from the first half of the same sentence?",
 "tail": "The main excerpt ends at an introduction or in mid-inference. Check the following clause and its local goal.",
 "range": "Later registered proof steps go past an unfinished main excerpt. Check the complete argument and its actual last sentence.",
 "direct": "Is the distinction between a direct relation and its path closure independently tested on a model or counterexample?",
 "comparable": "Does the argument give both extrema for the remaining comparable pairs, including equality?",
 "reduction": "For this instance of the generic construction, which previous step supplies its structural hypotheses?",
 "assumption": "Is the stated property an input hypothesis of the constructed object, or does it follow from the cited notation?",
 "scope": "Which decision or counting regime is in force? Distinguish supplied witnesses, input validation and the set of counted solutions.",
 "existence": "Does the implication preserve the same ambient parameters while allowing the output witness to differ from the input?",
 "consequence": "Is the stated downstream consequence of changing the relation checked as well as the local comparison?",
 "cover": "Which domain decomposition gives both coverage and exclusion for this map? Its declared type alone may not suffice.",
}


def after(src, lines):
    return compact(" ".join(lines(src["file"])[src["end_line"]:src["end_line"]+1]))


def check_node(n,nodes,checks,refs,statement,explicit,permitted,mentioned,names,lines,ask):
    owner=n["id"]
    src=n["source"]
    text=compact(src["excerpt"])
    clauses=n["clauses"]
    claims=" ".join(c["claim"] for c in clauses)
    goals=" ".join(c["claim"] for c in checks.values())
    by_id={c["id"]:c for c in clauses}
    # A direct use in a sibling clause cannot settle a conflict here.
    labels={d:name for name,d in names.items()}
    for c in clauses:
        if "roles" not in c:
            continue
        cid=c["id"]
        loc=c["source"]
        roles=c["roles"]
        direct=set(c["type_inputs"]+roles["definition"])
        classified=set(roles["check_only"]+roles["background"]) | {v["target"] for v in roles["via"]}
        conflicts=set()
        for ref in refs:
            target=ref.get("resolved_node")
            pos=ref["source"]
            if (target in nodes and target!=owner and pos["file"]==loc["file"]
                    and max(pos["start_line"],loc["start_line"])<=min(pos["end_line"],loc["end_line"])):
                if (ref["role"]=="statement" and target not in direct or
                        ref["role"]=="proof" and target in classified and target not in n["proof_dependencies"]):
                    conflicts.add(target)
        for d,ids in mentioned.items():
            if cid in ids and d not in direct and re.search(
                    r"(?<![\w-])"+re.escape(labels[d])+r"s?(?![\w-])", c["claim"],re.I):
                conflicts.add(d)
        for d in sorted(conflicts):
            ask("role_conflict",loc,related=[d],parts=[cid])
        # Keep a trace of weaker matches even when the author specified
        # the route. Missing role assignments remain visible for inspection.
        for d in sorted(set(checks.get(c.get("check"),{}).get("allowed_dependencies",[]))
                        | {d for d,ids in mentioned.items() if cid in ids}):
            if d in direct | conflicts or nodes.get(d,{}).get("kind")!="definition":
                continue
            if cid in mentioned.get(d,()):
                ask("term",loc,related=[d],parts=[cid])
            elif d in roles["background"]:
                ask("role_conflict",loc,related=[d],parts=[cid])
            else:
                ask("only_check",loc,related=[d],parts=[cid],level="inspect")
    for target,ids in mentioned.items():
        if target in statement:
            continue
        for cid in ids:
            c=by_id[cid]
            # Explicit per-clause choices are not derived from permissions.
            if "type_inputs" not in c:
                ask("term",c["source"],related=[target],parts=[cid])
    for dep in sorted(permitted-statement-set(mentioned)):
        origin=nodes.get(dep)
        if not origin or origin["kind"]!="definition":
            continue
        for c in clauses:
            if "type_inputs" in c or dep not in checks.get(c.get("check"),{}).get("allowed_dependencies",[]):
                continue
            if (dep in n["proof_dependencies"] or
                    has(r"\b(?:counting|existence|predicate|operation|recognition|membership)\b",c["claim"])):
                ask("only_check",c["source"],related=[dep],parts=[c["id"]],level="inspect")
    for dep in sorted(statement-permitted-explicit-set(mentioned)):
        if dep not in nodes or nodes[dep]["kind"]!="definition" or len(clauses)<2:
            continue
        risk=any(dep in c["allowed_dependencies"] and c["kind"]!="statement_clause" for c in checks.values())
        if risk or (dep not in n["proof_dependencies"] and len(clauses)>=4):
            ask("only_edge",src,related=[dep],level="inspect")

    for ref in refs:
        target=ref.get("resolved_node")
        if ref["role"]!="proof" or target in statement or target not in nodes:
            continue
        loc=ref["source"]
        line=compact(" ".join(lines(loc["file"])[loc["start_line"]-1:loc["end_line"]]))
        if nodes[target]["kind"]=="definition" and has(
                r"\b(?:suppose|assume|satisfies|extension of|subject to|obeying|arbitrary|under the)\b",line):
            ask("role",loc,related=[target])

    if n["kind"]=="construction":
        for risk in n["risks"]:
            for name,target in names.items():
                if target!=owner and target not in statement and re.search(
                        r"(?i)\b(?:is|yields?|produces?|defines?|gives?) (?:an? )?"+re.escape(name)+r"\b",risk["claim"]):
                    ask("output",risk["source"],related=[target],parts=[risk["id"]])
    proof=n.get("proof_source")
    if proof:
        later=[s["id"] for s in n["proof_steps"] if s["source"]["file"]==proof["file"]
               and s["source"]["end_line"]>proof["end_line"]]
        if later and has(r"[a-z,]$",proof["excerpt"].rstrip()):
            ask("range",proof,parts=later)
    if n["kind"]=="definition":
        if has(r"^(?:and|or|respectively|as well as)\b",text):
            ask("header",src)
        if has(r"\b(?:meaning that|given by|defined by|if and only if|whenever|provided that)$",text):
            ask("tail",src)
        if has(r"=\\?\{[^{}]+[:|][^{}]+\\?\}",text):
            for c in clauses:
                if has(r"\bcontains?\b",c["claim"]) and not has(r"\b(?:exactly|precisely|iff)\b",c["claim"]):
                    ask("exact",c["source"],parts=[c["id"]])
        for fn,domain in re.findall(r"\b([a-zA-Z])\s*:\s*([A-Z])\s*(?:\\to\b|\\rightarrow\b|→)", text):
            for c in clauses:
                args=re.findall(r"\b"+fn+r"\s*\(\s*([A-Z])\s*\)",c["source"]["excerpt"]+" "+c["claim"])
                for a in set(args)-{domain}:
                    inclusion=a+r"\s*(?:⊆|\\subseteq)\s*"+domain
                    if not re.search(inclusion,claims):
                        parent=nodes.get(n.get("parent_item"),{})
                        candidates=[s["id"] for s in parent.get("proof_steps",[]) if re.search(inclusion,s["claim"])]
                        ask("domain",c["source"],parts=[c["id"]],related=[a,domain,*candidates])
    if has(r"\bup to symmetry\b",text) and not has(r"\bsymmetr",goals):
        ask("symmetry",src)
    if has(r"\bexistence\b.*\bimplies\b",text) and not has(r"\b(?:witness|replace|different)\b",goals):
        ask("existence",src)
    if (has(r"\b(?:may give only|may fail to|need not imply)\b.*\bpath\b",text)
            or (n["kind"]=="definition" and has(r"\btransitiv\w*\b",text) and
                has(r"\b(?:shorten\w*|path|reachab\w*)\b",text+" "+" ".join(lines(src["file"])[src["end_line"]-1:src["end_line"]+1])))):
        if not n["risks"] and not has(r"\b(?:counterexample|model|failure)\b",goals):
            ask("direct",src)
    if has(r"(?:\\\{|[{])[^{}]+,[^{}]+,[^{}]+\\?\}\$? is a chain",text) and not has(
            r"\b(?:distinct|three.element|three.point)\b",text):
        ask("chain",src)
        for c in clauses:
            if has(r"\b(?:extra condition|distinct (?:points|elements))\b|[a-z0-9]<[a-z]<",c["claim"]) and not has(
                    r"\b(?:distinct|strictly between)\b|[a-z0-9]<[a-z]<",c["source"]["excerpt"]):
                ask("strength",c["source"],parts=[c["id"]])
        for s in n["proof_steps"]:
            if has(r"\b(?:antichain|at least \w+ (?:edges|strict steps)|size factor)\b",s["claim"]) and not has(
                    r"\b(?:coincid\w*|degenerat\w*|distinctness)\b",s["claim"]):
                ask("branch",s["source"],step=s["id"])
    if has(r"\b(?:supplied|provided as input)\b",text+" "+claims):
        for c in clauses:
            if has(r"\b(?:other role|other kind|other operation)\b",c["claim"]) and not has(
                    r"\bdecision\b",c["claim"]):
                ask("scope",c["source"],parts=[c["id"]])
        if has(r"\b(?:counting|counted)\b",text) and not has(
                r"\b(?:count every|count all|each valid|all labelled|only .{1,30} counted)\b",goals):
            first=(proof or src)["start_line"]
            doc=(proof or src)["file"]
            for j,line in enumerate(lines(doc)[first-1:first+3],first):
                if has(r"\b(?:only|all|each)\b.*\bcounted\b",line):
                    ask("scope",dict(file=doc,start_line=j,end_line=j))
                    break
            else:
                ask("scope",src,level="inspect")


def check_inference(n,s,site,nodes,steps,checks,facts,tables,lines,ask):
    sid=s["id"]
    loc=s["source"]
    text=compact(loc["excerpt"])
    ps=[facts[k] for k in s["premises"] if k in facts]
    claims=" ".join([s["claim"],*(checks[k]["claim"] for k in site["goals"])])
    direct=set(site["direct"])
    prior={origin for origin,_ in site["prior"]}
    permitted={d for g in site["goals"] for d in checks[g]["allowed_dependencies"]}

    def flag(rule,related=(),*,level="check",parts=()):
        ask(rule,loc,step=sid,related=related,parts=parts,level=level)

    if site["goals"] and direct-permitted:
        diff=direct-permitted
        flag("permission",diff,parts=[pid for d in diff for pid in site["direct"][d]])
    for p in ps:
        claim=p["claim"]
        if ("→" in claim or r"\to " in claim) and has(r"\b(?:allow\w* equality|including equality|possibly equal)\b",claim):
            flag("strict",p["dependencies"],parts=[p["id"]])
        for d in p["dependencies"]:
            origin=nodes.get(d)
            if not origin:
                continue
            supports=p.get("supporting_sources",[])
            if (origin["proof_steps"] and not any(v.get("producer") for v in supports)
                    and any(v["role"]=="earlier_result" for v in supports)
                    and has(r"\b(?:actual|specific|particular|piecewise|algorithm|witness|bijection)\b",claim)):
                candidates=[st["id"] for st in origin["proof_steps"] if any(
                    v["role"]=="earlier_result" and v["source"]["file"]==st["source"]["file"]
                    and v["source"]["start_line"]<=st["source"]["end_line"]
                    and v["source"]["end_line"]>=st["source"]["start_line"] for v in supports)]
                flag("origin",[d,*candidates],parts=[p["id"]])
            if (origin["kind"]=="construction" and origin["proof_steps"]
                    and has(r"\b(?:formula|expression|display)\b",claim)
                    and has(r"\b(?:realiz\w*|obtain|yields?|satisf\w*)\b",claim+" "+claims)
                    and not any(v.get("producer") for v in supports)):
                flag("transfer",[d,*[st["id"] for st in origin["proof_steps"]]],parts=[p["id"]])
            if (origin["kind"]=="definition" and has(r"\b(?:simple|distinct|acyclic|connected)\b",claim)
                    and has(r"\b(?:counting|notation|number of)\b",origin.get("label",""))):
                flag("assumption",[d],parts=[p["id"]])
            # A generic construction can be used at a concrete instance in this step.
            base=origin["source"]
            if (origin["kind"]=="construction" and has(r"^(?:for such|with this choice|for this particular)\b",
                                                       base["excerpt"][:130]) and
                    0<=loc["start_line"]-base["end_line"]<=10 and loc["file"]==base["file"]):
                # A nearby introduction of the literal symbol is a lead, not a binding.
                match=re.search(r"\$([A-Za-z])\$",base["excerpt"][:80])
                if match:
                    symbol=re.escape(match[0])
                    defs=[key for key,node in nodes.items() if key not in direct and key!=n["id"]
                          and node["source"]["file"]==base["file"]
                          and 0<base["start_line"]-node["source"]["end_line"]<=30
                          and re.search(r"(?i)\b(?:call|denote|write|form)\b[^.]{0,45}"+symbol,
                                        node["source"]["excerpt"])]
                    if defs:
                        ask("reduction",base,step=sid,related=[d,*defs],parts=[p["id"]])
    for d,paths in site["via"].items():
        t=nodes.get(d)
        if not t:
            continue
        table=has(r"\\(?:caption\b|begin\{tabular)",t["source"]["excerpt"])
        providers=[v for kind,v in paths if kind=="step"]
        if table and d in direct and providers and has(r"\b(?:intersect\w*|predecessor|successor|inver\w*)\b",claims):
            flag("prior",[d,*providers],level="inspect")
        if (table and d not in direct and any(kind=="node" for kind,_ in paths)
                and has(r"\b(?:successors?|predecessors?|outside|only to|every arrow)\b",text)
                and has(r"\b(?:only|every|all|outside|unique)\b",text+" "+claims)):
            flag("nested",[d,*[v for kind,v in paths if kind=="node"]],level="inspect")
        if (d not in direct and has(r"\b(?:bottom.output|top.output|extremal output|universal bounds)\b",claims)
                and has(r"\bbounded\b",t.get("label",""))):
            flag("bounds",[d,*[v for _,v in paths]])
    if has(r"\b(?:with no such|in the absence of|if no such)\b",text) and re.search(r"\b[A-Z]\s*=\s*[A-Z]\b",claims):
        candidates=[d for d in n["statement_dependencies"] if d not in direct and d in nodes and
                    nodes[d]["kind"]=="definition" and re.search(r"=\\\{",nodes[d]["source"]["excerpt"])]
        if candidates:
            flag("bridge",candidates)
    if has(r"\b(?:first|second|last|previous|preceding) (?:row|column)\b",text):
        nearby=[k for start,end,k in tables[loc["file"]] if 0<loc["start_line"]-end<=10
                and k!=n["id"] and k not in direct]
        if nearby:
            flag("row",nearby)
    if has(r"\b(?:both (?:inverse|composition)|mutually inverse|inverse compositions?|inverse in both|two.sided inverse)\b",claims):
        earlier=[k for k,t in steps.items() if k not in prior and t["source"]["file"]==loc["file"] and
                 t["source"]["start_line"]<loc["start_line"] and has(
                     r"\b(?:decod\w*|encod\w*|read\w*|inverse|bijection)\b",t["claim"])]
        if earlier:
            flag("inverse",earlier)
    if (has(r"\b(?:contradiction|impossible|would give|absurd)\b",text+" "+claims)
            and has(r"\b(?:associativ\w*|commutativ\w*|symmetr\w*)\b",text)
            and not any(p["kind"]=="hypothesis" for p in ps)):
        flag("temporary",prior)
    if has(r"\b(?:all other|remaining) pairs are comparable\b",text) and not has(
            r"\b(?:minimum|maximum|comparable[^.]{0,45}(?:extrema|bounds|join|meet))\b",
            s["claim"]+"."+".".join(checks[g]["claim"] for g in site["goals"])):
        flag("comparable",direct)
    if has(r"\b(?:overlap|well.defined|common cell|agree at)\b",claims) and has(
            r"\b(?:absor\w*|neutral\w*|identity)\b",claims) and len(site["goals"])<2:
        flag("overlap",parts=site["goals"])
    if (text.endswith((",",";")) and has(r"^(?:so|therefore|hence|thus)\b",after(loc,lines)) and "=" in claims):
        flag("tail",parts=site["goals"])
    if (has(r"\b(?:closure|transitive hull)\b",claims) and has(
            r"\b(?:thus|hence|argument|proof|test|prevent\w*|fail\w*|use\w*)\b",text)
            and not has(r"\b(?:test|decoder|decod\w*|fails?|prevents?)\b",claims)):
        flag("consequence",level="inspect")

    # Earlier *local* data, not globally named variables. Keep concrete
    # evidence separate from laws that govern all models of this kind.
    earliest=[u for u,t in steps.items() if u!=sid and t["source"]["file"]==loc["file"]
              and t["source"]["start_line"]<loc["start_line"] and
              has(r"\b(?:enumerat\w*|carrier|arrow matrix|listed points|explicit model|loops and bounds)\b",t["claim"])]
    if (earliest and not prior.intersection(earliest) and not any(p["kind"]=="definition"
            and not p["dependencies"] for p in ps) and has(
                r"\b(?:forc\w*|send|fix|common upper|common lower|exact union)\b",claims)):
        flag("model",earliest,level="inspect")
    if (has(r"\b(?:intersect\w*|sandwich\w*|image restrictions?)\b",claims)
            and any(p["kind"]=="hypothesis" and ("→" in p["claim"] or
                    has(r"\b(?:retraction|map|function)\b",p["claim"])) for p in ps) and not prior):
        flag("cover",direct,level="inspect")
