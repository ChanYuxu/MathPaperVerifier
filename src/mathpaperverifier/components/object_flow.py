"""Author preflight over typed, local mathematical uses. No verdicts or edge edits.

Every link in sites is a projection of the current registry. Suggestions are
kept apart, including lexical matches and possible *extra* premises. Never
infer permission or mathematical necessity from either kind of link.
"""
from collections import defaultdict
import re

from .object_signals import triage
from .role_index import role_index, role_keys
from .object_questions import check_node, check_inference, QUESTIONS


def terms(nodes):
    """Only unique descriptive definition names. No bare variables or global symbol aliases."""
    names = defaultdict(set)
    for k,n in nodes.items():
        if n["kind"] != "definition":
            continue
        label = re.split(r"[,(:]",n.get("label") or "")[0].strip().lower()
        if (re.fullmatch(r"[^\W\d_][\w-]{2,}(?: [\w-]+){0,2}",label)
                and len(label)>=5 and label not in {"definition","notation","completeness","relation","hypothesis"}):
            names[label].add(k)
    return {label:next(iter(keys)) for label,keys in names.items() if len(keys)==1}


def has_predicate(text, name):
    """Restrict mentions from line-level fragments to an identifiable predicate or table."""
    return bool(re.search(r"(?i)\b(?:for (?:the |an? )?|of (?:the |an? )?|is an? |&\s*)"+
                          re.escape(name)+r"s?\b",text) or
                (r"\begin{tabular" in text and re.search(r"(?i)\b"+re.escape(name)+r"s?\b",text)))


def _consumer(node, sid, goal_ids, owners, facts, steps):
    """Direct and one-hop provenance are distinct. Follow step IDs for longer paths."""
    s=steps[sid]
    direct=defaultdict(list)
    via=defaultdict(set)
    prior=[]
    for pid in s["premises"]:
        p=facts.get(pid)
        if p is None:  # a regional input may be supplied by the join
            continue
        for d in p["dependencies"]:
            direct[d].append(pid)
            source=owners.get(d)
            if source and (source["kind"] in {"definition","construction"} or
                           any(u["premise"] == pid and u["through"] for u in s.get("input_uses", ()))):
                for nested in source["statement_dependencies"]:
                    if nested!=node and nested!=d:
                        via[nested].add(("node",d))
        origin=p.get("step")
        if origin and p["node"]==node and origin in steps:
            prior.append([origin,pid])
            for old in steps[origin]["premises"]:
                for d in facts.get(old,{}).get("dependencies",()):
                    via[d].add(("step",origin))
    # A local permission is neither evidence of use nor a link from every premise.
    mapping = {}
    if "input_uses" in s:
        mapping["input_uses"] = s["input_uses"]
        mapping["by_goal"] = {g: [u["premise"] for u in s["input_uses"] if g in u["goals"]]
                              for g in goal_ids}
    return dict(**mapping,
                direct=dict(direct), prior=prior,
                via={k:[list(link) for link in sorted(v)] for k,v in sorted(via.items())},
                goals=goal_ids)


def compile_uses(inventory, lines):
    nodes={n["id"]:n for n in inventory["nodes"]}
    facts={p["id"]:p for p in inventory["premises"]}
    refs=defaultdict(list)
    for r in inventory["references"]:
        refs[r["node"]].append(r)
    names=terms(nodes)
    matcher=re.compile(r"(?<![\w-])("+ "|".join(re.escape(k) for k in sorted(names,key=lambda s:(-len(s),s)))+
                       r")s?(?![\w-])",re.I) if names else None
    tables=defaultdict(list)
    for k,n in nodes.items():
        src=n["source"]
        if re.search(r"\\(?:begin\{tabular\*?\}|caption\b)",src["excerpt"]):
            tables[src["file"]].append((src["start_line"],src["end_line"],k))
    owners={}
    used=set()
    for key,n in nodes.items():
        checks={c["id"]:c for c in n["required_checks"]}
        goals=defaultdict(list)
        for c in checks.values():
            if c.get("step") is not None:
                goals[c["step"]].append(c["id"])
        steps={s["id"]:s for s in n["proof_steps"]}
        sites={sid:_consumer(key,sid,goals[sid],nodes,facts,steps) for sid in steps}
        statements=set(n["statement_dependencies"])
        explicit=set()
        permitted=set()
        mentioned=defaultdict(list)
        clauses={}
        for c in n["clauses"]:
            deps=checks.get(c.get("check"),{}).get("allowed_dependencies",[])
            explicit.update(c.get("type_inputs",[]))
            explicit.update(c.get("roles",{}).get("definition",[]))
            permitted.update(deps)
            if matcher:
                for word in matcher.finditer(c["claim"]+" "+c["source"]["excerpt"]):
                    target=names.get(word[1].lower())
                    if target is None:
                        continue
                    if target!=key and c["id"] not in mentioned[target] and (
                            re.search(
                                r"(?<![\w-])"+re.escape(word[1])+r"s?(?![\w-])", c["claim"],re.I)
                            or target in deps or n["kind"]!="definition" and
                            (has_predicate(c["source"]["excerpt"],word[1]) or
                             has_predicate(n["source"]["excerpt"],word[1]))):
                        mentioned[target].append(c["id"])
            clauses[c["id"]]=dict(goal=c.get("check"),given=c.get("type_inputs"),permitted=deps)
        signals=[]
        def ask(rule,src,*,step=None,related=(),parts=(),level="check"):
            signals.append(dict(rule=rule, step=step, file=src["file"],
                                lines=[src["start_line"],src["end_line"]], related=sorted(set(related)),
                                parts=sorted(set(parts)), level=level))
            used.add(rule)
        check_node(n,nodes,checks,refs[key],statements,explicit,permitted,mentioned,names,lines,ask)
        for sid,s in steps.items():
            # Prefer the exact occurrence and premise IDs over any text match.
            # Referencing a carried object need not entail using it directly.
            for u in s.get("input_uses", ()):
                if not u["through"]:
                    continue
                for ref in refs[key]:
                    if (ref.get("role") == "proof" and ref.get("local_step") == sid
                            and ref.get("local_premise") == u["premise"]
                            and ref.get("resolved_node") in u["through"]):
                        ask("occurrence_path", ref["source"], step=sid,
                            related=[ref["resolved_node"]], parts=[u["premise"]])
            check_inference(n,s,sites[sid],nodes,steps,checks,facts,tables,lines,ask)
        # Decide before merging two different objects from the same passage.
        active, context = triage(signals, n, nodes, facts, checks, names, refs[key], lines)
        def grouped(items):
            result={}
            for row in items:
                lookup=(row["rule"],row["step"],row["file"],tuple(row["lines"]),row["level"],row.get("reason"))
                target=result.setdefault(lookup,dict(row))
                for field in ("related","parts"):
                    target[field]=sorted(set(target[field]).union(row[field]))
            return list(result.values())
        questions=grouped(active)
        owners[key]=dict(clauses=clauses,steps=sites,questions=questions,context=grouped(context),
                         roles=role_index(n,facts),
                         role_keys=role_keys(n,nodes,facts,refs[key],checks,questions,
                                             [u for u in inventory.get("citation_uses",[]) if u["node"]==key]))
    return dict(schema="mpv-object-use/1",advisory_only=True,owners=owners,
                prompts={k:QUESTIONS[k] for k in sorted(used)})


def repeated_questions(previous, inventory, index, lines):
    """Compare navigation content *only*, never review or inference validity.

    The caller establishes common frozen text and a trusted prior inventory.
    A prompt repeats only if its local source, check, named inputs and prior
    step paths still match. Other proofs of the same theorem need not match.
    This filter never applies to reviewer decisions or open findings.
    """
    from ..core.contracts import digest

    def signatures(data,flow):
        nodes={n["id"]:n for n in data["nodes"]}
        premises={p["id"]:p for p in data["premises"]}
        refs=defaultdict(list)
        for field in ("references","citation_uses"):
            for row in data[field]:
                refs[row["node"]].append(row)
        steps={k:{s["id"]:s for s in n["proof_steps"]} for k,n in nodes.items()}
        checks={k:{c["id"]:c for c in n["required_checks"]} for k,n in nodes.items()}
        out={}
        for k,v in flow["owners"].items():
            n=nodes[k]
            for j,q in enumerate(v["questions"]):
                def touches(src):
                    return (q["file"]==src["file"] and src["start_line"]<=q["lines"][1]
                            and q["lines"][0]<=src["end_line"])
                dependencies=set()
                selected=[]
                for name in q["related"]:
                    if name in nodes:
                        dependencies.add(name)
                    for key,by_step in steps.items():
                        if name in by_step:
                            selected.append((key,name))
                if q["step"] is not None:
                    selected.append((k,q["step"]))
                else:
                    selected.extend((k,s["id"]) for s in n["proof_steps"] if touches(s["source"]))
                clauses=[c for c in n["clauses"] if c["id"] in q["parts"] or touches(c["source"])]
                goals={c["check"] for c in clauses if c["check"]}
                goals.update(ch for risk in n["risks"] if touches(risk["source"]) for ch in risk["checks"])
                local=[checks[k][g] for g in sorted(goals) if g in checks[k]]
                for c in local:
                    dependencies.update(c["allowed_dependencies"])
                for c in clauses:
                    dependencies.update(c.get("type_inputs",()))
                path={}
                while selected:
                    key,sid=selected.pop()
                    if (key,sid) in path:
                        continue
                    item=steps[key][sid]
                    ps=[premises[p] for p in item["premises"]]
                    targets=[c for c in checks[key].values() if c.get("step")==sid]
                    path[key,sid]=[item,ps,targets]
                    for c in targets:
                        dependencies.update(c["allowed_dependencies"])
                    for p in ps:
                        dependencies.update(p["dependencies"])
                        if p.get("step") in steps[key]:
                            selected.append((key,p["step"]))
                        for support in p.get("supporting_sources",()):
                            if target:=support.get("producer"):
                                selected.append((target["node"],target["step"]))
                # Review navigation uses the declared inputs, not permissions
                # of unrelated proof steps or display ordering of the index.
                origins={}
                while dependencies:
                    key=dependencies.pop()
                    if key not in nodes or key in origins:
                        continue
                    node=nodes[key]
                    origins[key]=[node["label"],node["source"],node["clauses"],node["statement_dependencies"]]
                    dependencies.update(node["statement_dependencies"])
                out[k,j]=digest([k,q,n["source"],n["statement_dependencies"],clauses,local,
                                  [r for r in refs[k] if touches(r["source"])],
                                  [[a,b,path[a,b]] for a,b in sorted(path)],origins])
        return out
    baseline=compile_uses(previous,lines)
    old=signatures(previous,baseline)
    new=signatures(inventory,index)
    known=set(old.values())
    repeats=defaultdict(list)
    for (k,j),sig in new.items():
        if sig in known:
            repeats[k].append(j)
    old_roles={stamp for v in baseline["owners"].values() for stamp in v["role_keys"].values()}
    roles=defaultdict(list)
    for key,v in index["owners"].items():
        for j,stamp in v.get("role_keys",{}).items():
            if stamp in old_roles:
                roles[key].append(int(j))
    return dict(base=digest(previous),current=digest(inventory),total=len(new),unchanged_roles=dict(roles),
                unchanged=dict(repeats),advisory_only=True)
