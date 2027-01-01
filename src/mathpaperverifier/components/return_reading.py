"""Once per returning source reader. Source evidence and requested decisions remain unchanged."""
from ..core.contracts import digest, require, digest_without
from ..core.files import read_json_at
from . import argument_review

PRIOR = "prior-graph-findings.json"
IMPACT = "coverage-impact.json"
ORDER = "source-round.json"


def objection_table(prior, book):
    """Intern only exact text slices. Source positions, claims and all other fields remain."""
    from copy import deepcopy
    columns = ["id","node","kind","scope","source","claim"] + sorted(
        set().union(*(r.keys() for r in prior)) - {"id","node","kind","scope","source","claim"})
    sources = [(i,row["file"],row["text"]) for i,row in enumerate(book,1)
               if isinstance(row,dict) and "passages" in row and isinstance(row.get("text"),str)]
    output = []
    for origin in prior:
        row=deepcopy(origin)
        source=row.get("source")
        if source and isinstance(source.get("excerpt"),str) and len(source["excerpt"]) > 45:
            text=source["excerpt"]
            sites=[(i,value) for i,name,value in sources if name==source["file"] and text in value]
            if len(sites)==1 and sites[0][1].count(text)==1:
                ln,full=sites[0]
                left=full.index(text)
                source["excerpt"]={"book":[ln,left,left+len(text)]}
        if source and set(source)=={"file","start_line","end_line","offsets","excerpt"}:
            row["source"]=[source[k] for k in ("file","start_line","end_line","offsets","excerpt")]
        fields=[row.get(k) for k in columns]
        while fields and fields[-1] is None:
            fields.pop()
        output.append(fields)
    table={"fields":columns,"rows":output}
    require(restore_prior(table,book)==prior,"Return packet changed a prior objection.")
    return table


def restore_prior(table, book):
    """Round-trip assertion at the transport boundary. Nonuniform schemas fall back."""
    from copy import deepcopy
    result=[]
    for values in table["rows"]:
        row=dict(zip(table["fields"],deepcopy(values)+[None]*(len(table["fields"])-len(values)),strict=True))
        source=row.get("source")
        if isinstance(source,list):
            source=dict(zip(("file","start_line","end_line","offsets","excerpt"),source,strict=True))
            row["source"]=source
        if source and isinstance(source.get("excerpt"),dict):
            n,a,b=source["excerpt"]["book"]
            source["excerpt"]=book[n-1]["text"][a:b]
        result.append(row)
    return result


def path_table(impact):
    """Do not send execution identities. A shared path never implies a joint decision."""
    paths, rows = [], []
    for row in impact["items"]:
        require(set(row) <= {"binding","reviewer","id","key","node","check","match","support_paths"},
                "Unknown scope detail.")
        refs=[]
        for path in row.get("support_paths",[]):
            if path not in paths:
                paths.append(path)
            refs.append(paths.index(path)+1)
        rows.append([row[k] for k in ("id","key","node","check","match")]+[refs])
    return {"sha256":impact["sha256"],"sections":impact["sections"],
            "columns":["id","key","node","check","match","paths (1-based)"],"items":rows,"paths":paths}


def companion(work,request,book):
    """Only a hash-bound native Step 2 assignment may request this view."""
    options=request["task"]["options"]
    if (request["task"].get("role")!="graph_review" or not options.get("argument_sha256")
            or options.get("adjudication_scope_sha256") or not book):
        return None
    spec = read_json_at(work, argument_review.PACKET)
    require(spec["sha256"]==options["argument_sha256"]==digest_without(spec, "sha256")
            and spec["checklist_sha256"]==request["graph_assignment"]["checklist_sha256"]
            and spec["sha256"]==book[0]["argument_sha256"], "Stale review companion.")
    argument_review.check_files(work,spec)
    if spec["prior_sha256"]==digest([]) and not spec["impact_sha256"]:
        return None
    order=read_json_at(work, ORDER)
    note={"directions":("Read these records once. Keep the fields in order, absent trailing cells are null. "
            "Source arrays give file, first line, last line, offsets and excerpt. "
            "book=[line,start,end] quotes argument-book.jsonl line (1-based), text[start:end]. "
            "Decide each ID independently. Check disagreements and unregistered uses against the manuscript. "
            "The full records with provenance remain available for targeted lookups.")}
    if set(order) <= {"checklist_sha256","guide","positions","section_returns","unchanged_matches"}:
        note[ORDER]={k:v for k,v in order.items() if k in ("section_returns","unchanged_matches")}
    if spec["prior_sha256"]!=digest([]):
        note[PRIOR]=objection_table(read_json_at(work, PRIOR),book)
    if spec["impact_sha256"]:
        note[IMPACT]=path_table(read_json_at(work, IMPACT))
    return note
