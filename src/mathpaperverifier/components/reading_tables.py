"""Reversible shorthand for the *reading* copy only. No change to review eligibility."""
from collections import Counter
from . import reading_links
from ..core.contracts import digest, require

# Table rows always retain literal local IDs and exact passage keys. An absent
# trailing field or interior null here means absent in the compact input.
FIELDS = {
    "units":"unit kind ids group subject target role",
    "assigned_nodes":"id kind label source origin ordinal section scope_role main_result clauses required_checks statement_dependencies proof_source proof_steps proof_dependencies proof_section risks sources tex_label printed_number parent_item supplement_number context_dependencies pdf_location proof_pdf_location",
    "reference_context":"id kind label source origin statement_dependencies proof_source proof_steps proof_dependencies required_checks tex_label",
    "comparison_hints":"source compare readings",
    "candidate_scope_differences":"item candidate source independent_dependency_differences",
    "census_location_candidates":"node enclosing_roles exact_excerpt",
    "problems":"problem ids registry observation",
    "independent_nodes":"id kind section source claim dependencies proof_steps clauses risks",
    "independent_sections":"id source reason",
    "census_sections":"id source reason",
    "sources":"role span",
    "sections":"id level ordinal source title",
    "alternative_support":"observed node checks reason",
    "readings":"node role resolved_node",
    "changes":"statement_change occurrence_index",
    "uses":"node step reading",
    "proof":"file start_page end_page status tex_label",
    "statement":"file start_page end_page status tex_label",
    "items":"observed node checks reason",
    "premises":"id node kind source claim dependencies step supporting_sources",
    "proof_steps":"id source claim premises passage reading input_uses",
    "input_uses":"premise subject purpose goals direct through",
    "required_checks":"id kind source claim step allowed_dependencies",
    "risks":"id source claim kind checks",
    "clauses":"id source claim check type_inputs",
    "independent_references":"id source target role reason",
    "premise_origin_bindings":"premise node target origin_source reference reference_source use_source",
    "supporting_sources":"source role reason producer",
    "dependencies":"target role source reason",
    "registered_context":"id label kind source",
    "cross_references":"node candidate resolution scope",
    "candidate":"id command target source",
    "resolution":"node command target source role reason resolved_node use local_step local_premise label_owner",
    "independent_dependency_differences":"target role source reason inventory_target",
    "citation_uses":"id node source external bibliographic_source result premises role step direction context transition",
    "external_results":"id bibliographic_key title url version locator statement source correction",
}
FIELDS = {k:v.split() for k,v in FIELDS.items()}
TEXT = {"claim","reason","direction","result","statement"}
WORDS = "same_text"
PRIOR = "prior_rows"
ISSUES = "same_objections"
EXCERPT = "source_slice"


def _collect(value, counts):
    if isinstance(value,dict):
        for k,v in value.items():
            if k=="items" and isinstance(v,list):
                for row in v:
                    if isinstance(row,list) and len(row)==5 and isinstance(row[2],str) and len(row[2])>40:
                        counts[row[2]]+=1
            if k in TEXT and isinstance(v,str) and len(v)>40:
                counts[v]+=1
            else:
                _collect(v,counts)
    elif isinstance(value,list):
        for v in value:
            _collect(v,counts)


def restore(lines, prior):
    """Inverse on assigned inputs, including every earlier objection."""
    lines = reading_links.restore(lines)
    header = lines[0]
    shared = {i:lines[i-1]["wording"] for i in range(header.get("wording",len(lines)+1),len(lines)+1)}
    tables = header["columns"]
    owners = {r[1]:r[3] for r in lines[1:] if isinstance(r,list) and len(r)>=4 and r[0]=="owner"}
    def unpack(v,key=None):
        if header.get("local_checks") and isinstance(v,str) and v.startswith("@") and "." in v:
            owner, _, pos = v[1:].partition(".")
            if owner.isdecimal() and pos.isdecimal():
                return owners[int(owner)][int(pos)-1]
        if isinstance(v,dict):
            if set(v)=={EXCERPT}:
                n,start,end = v[EXCERPT]
                return lines[n-1]["text"][start:end]
            if set(v)=={WORDS}:
                return shared[v[WORDS]]
            if set(v)=={ISSUES}:
                return lines[v[ISSUES]-1]["objections"]
            if set(v)=={PRIOR}:
                return {"prior_objections":[{k:prior[i-1][k] for k in fields} for i,fields in v[PRIOR]]}
            return {k:unpack(w,k) for k,w in v.items()}
        if isinstance(v,list):
            if key in tables and v and v[0]=="row":
                return {k:unpack(x,k) for k,x in zip(tables[key],v[1:]) if x is not None}
            return [unpack(x,key) for x in v]
        return v
    return [unpack(r) for r in lines[1:header.get("wording",len(lines)+1)-1]]


def _alias_collision(v):
    if isinstance(v,dict):
        return any(_alias_collision(x) for x in v.values())
    if isinstance(v,list):
        return any(_alias_collision(x) for x in v)
    if isinstance(v,str) and v.startswith("@"):
        n,_,k = v[1:].partition(".")
        return n.isdecimal() and k.isdecimal()
    return False


def compact(lines, prior):
    """Keep every display field. Never merge mathematical judgments by text."""
    counts=Counter()
    _collect(lines[1:],counts)
    shared = {}
    tables = {}
    # A local check is displayed in full in the numbered owner table. Only
    # exact, unique references to that entry can use the short form.
    names = {}
    for r in lines[1:]:
        if isinstance(r,list) and len(r)>=4 and r[0]=="owner":
            for pos,name in enumerate(r[3],1):
                names[name] = None if name in names else f"@{r[1]}.{pos}"
    used = set()
    blocks = [(n,r["file"],r["text"]) for n,r in enumerate(lines,1)
              if isinstance(r,dict) and "passages" in r and "file" in r and isinstance(r.get("text"),str)]
    slices = {}
    prior_by_id = {(f.get("node"),f["id"]):i for i,f in enumerate(prior,1)}
    def pack(value, key=None):
        if isinstance(value,list):
            # Statement deltas quote literal TeX which often already appears
            # in this reader's source blocks. Keep the original locator.
            if (len(value)==2 and isinstance(value[0],str) and isinstance(value[1],str)
                    and len(value[1])>=80 and ":" in value[0]):
                label, text = value
                filename = label.rsplit(":",1)[0]
                pair = filename,text
                if pair not in slices:
                    places = [(n,s.index(text)) for n,f,s in blocks if f==filename and text in s]
                    if len(places)==1:
                        n,lo = places[0]
                        if lines[n-1]["text"].find(text,lo+1)<0:
                            slices[pair]=[n,lo,lo+len(text)]
                    slices.setdefault(pair,None)
                if slices[pair]:
                    return [label,{EXCERPT:slices[pair]}]
            return [pack(x,key) for x in value]
        if not isinstance(value,dict):
            if (key in {"checks","check","required_checks","id","goals","allowed_dependencies"}
                    and isinstance(value,str) and len(value)>16 and names.get(value)):
                used.add(names[value])
                return names[value]
            if (key in TEXT or key=="items") and isinstance(value,str) and counts[value]>1:
                return {WORDS:shared.setdefault(value,len(lines)+len(shared)+1)}
            return value
        if set(value)=={"prior_objections"} and prior:
            refs = []
            for finding in value["prior_objections"]:
                i=prior_by_id.get((finding.get("node"),finding["id"]))
                if not i or not all(k in prior[i-1] and prior[i-1][k]==v for k,v in finding.items()):
                    break
                refs.append([i,list(finding)])
            else:
                return {PRIOR:refs}
        fields = FIELDS.get(key)
        if fields and value and value.keys() <= set(fields) and None not in value.values():
            tables[key]=fields
            cells = [pack(value.get(k),k) for k in fields]
            while cells and cells[-1] is None:
                cells.pop()
            return ["row",*cells]
        return {k:pack(x,k) for k,x in value.items()}

    rows = [pack(row) for row in lines[1:]]
    # One signed set often applies to dozens of distinct changes. Keep
    # order, owner and ID. Never coalesce the decisions about its effects.
    seen_issues = {}
    for number,row in enumerate(rows,2):
        if isinstance(row,dict) and "group" in row and row.get("objections"):
            first = seen_issues.setdefault(digest(row["objections"]),number)
            if first!=number:
                row["objections"] = {ISSUES:first}
    header = {**lines[0],"columns":tables,
              "reading":"Rows starting with 'row' use the enclosing key's columns. Missing columns are absent. "
                        "same_text indexes wording by exact text only. Keep the distinct local uses and judgments. "
                        "same_objections points to the exact ordered objection list on that line. "
                        "prior_rows lists [one-based position, fields] in the required prior-graph-findings.json."}
    if any(slices.values()):
        header["source_slice"] = "[book line, start, end] reproduces literal text[start:end]. Keep the printed locator."
    if used:
        header["local_checks"] = ("@N.K is check K of owner N (both 1-based) in the owner table. "
                                  "Use the literal name or that exact alias only with its owner. Verify each use.")
    if shared:
        header["wording"]=len(rows)+2
        rows.extend({"wording":text} for text in shared)
    header,rows = reading_links.compress(header,rows)
    output = [header,*rows]
    # Older or unrecognized input shapes must remain legible. Do not allow
    # a data string or object to be interpreted as a codec instruction.
    try:
        if (digest(restore(output, prior)) != digest(lines[1:])
                or (used and any(_alias_collision(row) for row in lines[1:]))):
            return lines
    except (KeyError,TypeError,IndexError,ValueError):
        return lines
    return output


def wording_lines(x):
    if isinstance(x,dict):
        if set(x)=={EXCERPT}:
            yield x[EXCERPT][0]
        elif set(x)=={WORDS} or set(x)=={ISSUES}:
            yield next(iter(x.values()))
        else:
            for v in x.values():
                yield from wording_lines(v)
    elif isinstance(x,list):
        for v in x:
            yield from wording_lines(v)


def reading_order(lines):
    """Route a source block or comparison to its earliest consumer inside this one reader."""
    header = lines[0]
    cards = header["cards"]
    initial = {1}
    if header["common"]:
        first,last = header["common"]
        initial.update(i for i in range(first,last+1) if "group" not in lines[i-1])
    if "wording" in header:
        initial.update({w for i in initial for w in wording_lines(lines[i-1])})
    claimed = set(initial)
    chunks = [sorted(initial)]
    for first,last in cards:
        row = lines[first-1]
        wanted = set(range(first,last+1))|set(row["context_lines"])|set(row["source_lines"])
        wanted.update(row.get("premise_lines",[]))
        if "columns" in header:
            wanted.update({w for i in wanted for w in wording_lines(lines[i-1])})
        chunks.append(sorted(wanted-claimed))
        claimed.update(wanted)
    # All common evidence, including passages with no individual owner and
    # all unplaced objections, belongs in the reading too.
    chunks[0].extend(sorted(set(range(1,len(lines)+1))-claimed))
    require(Counter(n for part in chunks for n in part)==Counter(range(1,len(lines)+1)),
            "Assigned reading must include every evidence line exactly once.")
    return chunks
