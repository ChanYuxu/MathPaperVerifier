"""Pin an isolated draft to literal TeX. Only registry binding can assign a formal node."""
from pathlib import Path
import re

from ..core.contracts import digest, require
from ..core.files import inside, verify_tree, read_json_at
from ..core.policy import payload_path, data
from ..core.tex_proofs import _MARK, _OPAQUE
from . import core_contract as contract


def literal_proofs(text):
    """Only complete, nonnested, uniquely starting proof environments."""
    masked = re.sub(r"(?m)(?<!\\)((?:\\\\)*)%[^\n]*", lambda m:m[1]+" "*(len(m[0])-len(m[1])), text)
    if _OPAQUE.search(masked):
        return {}
    rows, stack = {}, []
    for m in _MARK.finditer(masked):
        if m[1] == "begin":
            stack.append(m)
            continue
        if not stack:
            return {}
        start = stack.pop()
        if start[0].split("{")[1] != m[0].split("{")[1]:
            return {}
        if stack or start[0] != r"\begin{proof}":
            continue
        body = masked[start.end():m.start()]
        if not body.strip() or _MARK.search(body) or re.search(r"\\(?:input|include|subfile)\b",body):
            continue
        line = masked.count("\n",0,start.start())+1
        end = masked.count("\n",0,m.end())+1
        if line in rows:
            return {}
        rows[line] = end
    return {} if stack else rows


def proof_window(text, anchor):
    """Accept a full proof or a lead-selected range strictly inside a single literal proof."""
    proofs = literal_proofs(text)
    first = anchor[1]
    if len(anchor)==2:
        return proofs.get(first)
    end = anchor[2]
    if (type(end) is not int or end<first or
            not any(a < first <= end < b for a,b in proofs.items())):
        return None
    if not any(s.strip() and not s.lstrip().startswith("%") for s in text.splitlines()[first-1:end]):
        return None
    return end


def provisional(ctx, project, order, controls, *, candidate_only=False):
    """A literal source window and lead-specified API, with no invented registry."""
    require(set(order)=={"file","pins","anchors","base_sha256","route"} and len(order["anchors"])==1,
            "Stage one explicit proof per independent file.")
    file=order["file"]
    require(re.fullmatch(r"PaperOrder/Section[0-9]+\.lean",file), "Use a paper proof module.")
    slot=order["anchors"][0]
    anchor=slot["anchor"]
    require(isinstance(anchor,list) and len(anchor) in (2,3) and isinstance(anchor[0],str)
            and type(anchor[1]) is int and anchor[1]>0, "Need exact TeX file and proof opening line.")
    name,line=anchor[:2]
    intake=ctx.inputs["intake"]
    root = Path(intake["artifact"])
    verify_tree(root, intake["manifest"])
    if "component-result.json" in intake["manifest"]["files"]:
        require(read_json_at(root, "component-result.json")==intake["result"],"Changed intake result.")
    view=payload_path(ctx.inputs,"intake",data(ctx.inputs,"intake")["view"])
    require(name.endswith(".tex") and inside(view,name).relative_to(view).as_posix()==name, "Use canonical TeX.")
    text=inside(view,name).read_text()
    end=proof_window(text,anchor)
    require(end,"Expected a complete proof or an exact inner range. Wait for a checked order.")
    span=dict(file=name,start_line=line,end_line=end,excerpt="\n".join(text.splitlines()[line-1:end]))
    key="draft-"+digest(span)[:24]
    spec=dict(file=file,targets=[key],requires=[],spans=[span],items=[{"proof_source":span}],
              locations={key:[file,file]},source_sha256=digest(span),provisional=True)
    if candidate_only:
        spec["candidate_only"] = True
    return contract.seal(project,spec,{**order,"goals":{key:slot["header"]}},intake["manifest"]["sha256"],controls)


def verify_candidate(ctx, job, controls):
    """Reconstruct the sealed proposal from the immutable base, even after the append."""
    original = provisional(ctx, inside(job.root,"base"),job.advance,controls,candidate_only=True)
    require(original==job.spec, "Changed draft source, header or base.")
    base = inside(job.root/"base",original["file"]).read_text()
    contract.validate_suffix(base,base+job.suffix,original)


def bind(project, order, source, controls, draft, suffix):
    """Re-resolve the original owner, imports and header. Replace only the marker."""
    resolved=contract.resolve_prepared(order,source)
    bound=contract.plan(project,source["result"]["data"],resolved,draft["intake_sha256"],controls=controls)
    require(bound["inputs"]==draft["inputs"] and bound["names"]==draft["names"]
            and bound["route"]==draft["route"] and len(bound["targets"])==1,
            "The staged interface changed.")
    old,new=draft["spans"][0],bound["spans"][0]
    require(all(old[k]==new[k] for k in ("file","start_line","end_line","excerpt")),
            "The checked proof window differs from the staged source.")
    head=draft["headers"][0]
    require(head.splitlines()[-1]==bound["headers"][0].splitlines()[-1] and suffix.startswith(head),
            "The theorem statement changed.")
    base=inside(project,draft["file"]).read_text()
    contract.validate_suffix(base,base+suffix,draft)
    updated=bound["headers"][0]+suffix[len(head):]
    contract.validate_suffix(base,base+updated,bound)
    return bound,updated
