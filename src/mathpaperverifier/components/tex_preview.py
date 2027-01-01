"""Independent TeX rendering. Its auxiliary labels aid navigation, never a mathematical verdict."""
from collections import Counter
from pathlib import Path
import os
import re
import shutil

from ..core.contracts import ComponentInfo, ContractError, Result, digest, load_json, require, write_json
from ..core.files import freeze_tree, inside, file_sha256
from ..pipeline.tex_backbone import LABEL, _clean
from ..runtime.process import execute

DISPLAY = re.compile(r"\\begin\s*\{(equation|align|gather|multline|eqnarray)(\*?)\}(.*?)\\end\s*\{\1\2\}",re.S)
REF = re.compile(r"\\newlabel\s*\{([^{}]*)\}\s*\{")
FORMULA = re.compile(r"\\(?:notag|nonumber)\b")
SIMPLE_NUMBER = re.compile(r"[A-Za-z0-9.()\-]{1,48}")


def fields(line, pos):
    result=[]
    while pos<len(line) and line[pos]=="{":
        start=pos+1
        depth=1
        pos+=1
        while pos<len(line) and depth:
            if line[pos]=="\\":
                pos+=2
                continue
            depth+=(line[pos]=="{")-(line[pos]=="}")
            pos+=1
        if depth:
            break
        result.append(line[start:pos-1])
    return result


def parse_aux(paths):
    labels={}
    repeated=set()
    for path in paths:
        for line in path.read_text(errors="replace").splitlines():
            if not (m:=REF.match(line)):
                continue
            name=m[1]
            values=fields(line,m.end())
            if len(values)<2 or len(name)>300 or len(values[0])>512:
                continue
            if name in labels:
                repeated.add(name)
            labels[name]={"number":values[0],"page":int(values[1]) if re.fullmatch(r"[0-9]{1,6}",values[1]) else None}
    return {k:v for k,v in labels.items() if k not in repeated and not k.endswith("@cref")},sorted(repeated)


def instrument(root, graph):
    """Patch the disposable mirror only. Leave all original offsets and hashes intact."""
    references={}
    for path in sorted(root.rglob("*.tex")):
        name=path.relative_to(root).as_posix()
        text=path.read_bytes().decode("utf-8")
        clean=_clean(text)
        inserts=[]
        def marker(offset,part,node=None,existing=None,numbered=True):
            key=existing or "mpv-auto-"+digest([name,offset,part])[:24]
            if existing is None and numbered:
                inserts.append((offset,r"\label{"+key+"}"))
            references[key]={"file":name,"line":text.count("\n",0,offset)+1,"part":part,"node":node,
                             "numbered":numbered,"authored":existing is not None}
        for node in graph["nodes"]:
            for part,field in (("statement","source"),("proof","proof_source")):
                span=node.get(field)
                if not span or span["file"]!=name:
                    continue
                match=re.compile(r"\\begin\s*\{([^{}]+)\}(?:\s*\[[^\]]*\])?").match(clean,span["start_char"])
                if not match:
                    continue
                existing=node.get("tex_label") if part=="statement" else None
                marker(match.end(),part,node["id"],existing,not match[1].endswith("*"))
        for env in DISPLAY.finditer(clean):
            body=env[3]
            ends=[len(body)]
            if env[1] in ("align","gather","eqnarray") and r"\begin" not in body:
                ends=[x.start() for x in re.finditer(r"\\\\(?:\[[^\]]+\])?",body)]+ends
            start=0
            for end in ends:
                line=body[start:end].rstrip()
                if line.strip() and (not env[2] or r"\tag" in line) and not FORMULA.search(line):
                    label=LABEL.search(line)
                    marker(env.start(3)+start+len(line),"equation",existing=label[1] if label else None)
                start=end+2
        for pos,tag in sorted(inserts,reverse=True):
            text=text[:pos]+tag+text[pos:]
        if inserts:
            path.write_bytes(text.encode())
    return references


def line_pages(root, source, allowed):
    """Physical pages by input line. Discard system paths, ambiguous lines and all SyncTeX content."""
    # Marker insertion in instrument() never introduces a newline. Only local
    # manuscript files can be linked. A failed index leaves the labels usable.
    import gzip
    import zlib
    archive=source.parent/"mpv-reading.synctex.gz"
    files,lines={},{}
    work=os.path.abspath(root)
    allowed={os.path.normpath(os.path.join(work,p)):p for p in allowed if p.lower().endswith(".tex")}
    page=None
    remaining=32*1024*1024
    try:
        with gzip.open(archive,"rb") as stream:
            while raw:=stream.readline(65537):
                if len(raw)>65536:
                    return {}
                remaining-=len(raw)
                if remaining<0:
                    return {}
                if raw.startswith(b"Input:"):
                    _,tag,name=raw.rstrip(b"\r\n").split(b":",2)
                    key=os.path.normpath(os.path.join(str(source.parent.absolute()),os.fsdecode(name)))
                    files[tag]=allowed.get(key)
                elif raw.startswith(b"{"):
                    page=int(raw[1:])
                elif raw.startswith(b"}"):
                    page=None
                elif page and 0 < page < 100000 and (m:=re.match(rb"^[xgkh$(r\[](\d+),(\d+)(?:,\d+)?:",raw)):
                    path=files.get(m[1])
                    if path:
                        lines.setdefault(path,{}).setdefault(str(int(m[2])),set()).add(page)
    except (OSError,ValueError,EOFError,zlib.error):
        return {}
    return {name:{line:next(iter(pages)) for line,pages in rows.items() if len(pages)==1}
            for name,rows in lines.items()}


def compile_mirror(context):
    root=context.work/"mirror"
    origin=context.run/"inputs/manuscript"
    entry=context.config["entrypoint"]
    require(entry.lower().endswith(".tex"),"The selected source is not TeX.")
    graph=load_json(context.run/"graphs/initial.json")
    require(digest(graph)==load_json(context.run/"bindings.json")["backbone"],"Frozen source backbone changed.")
    freeze_tree(origin, root)
    references=instrument(root,graph)
    source=inside(root,entry)
    head=source.read_text(encoding="utf8")[:20000]
    tool="xelatex" if re.search(r"(?:fontspec|xeCJK|ctex|unicode-math)",head) else "pdflatex"
    engine=shutil.which(tool)
    require(engine,tool+" unavailable.")
    env={"PATH":os.environ.get("PATH",""),"HOME":str(context.work),"openin_any":"p","openout_any":"p",
         "shell_escape":"f","TEXMFOUTPUT":str(root),"TEXMFVAR":str(context.work/"tex-cache"),
         "max_print_line":"4000","SOURCE_DATE_EPOCH":"946684800","LC_ALL":"C"}
    require(not source.name.startswith("-"), "Invalid TeX entrypoint.")
    for i in range(2):
        execute([engine,"-no-shell-escape","-halt-on-error","-interaction=nonstopmode","-jobname=mpv-reading",
                 "-synctex=1","-file-line-error","./"+source.name],source.parent,context.work/f"pass-{i+1}",env=env,
                 timeout=min(45,context.config["command_timeout_seconds"]),cancelled=context.cancelled)
    labels,ambiguous=parse_aux(root.rglob("*.aux"))
    # Never infer an official mathematical edge or create an original item from a label.
    for label,ref in references.items():
        match=labels.get(label,{})
        ref["number"]=match.get("number") if ref["numbered"] and ref["part"]!="proof" else None
        ref["page"]=match.get("page") if ref["numbered"] else None
    pdf=inside(root,str(source.parent.relative_to(root)/"mpv-reading.pdf"))
    require(pdf.stat().st_size<=96*1024**2,"Generated reading copy is too large.")
    allowed=load_json(context.run/"bindings.json")["source"]["files"]
    pages=line_pages(root,source,allowed)
    return pdf,{"records":references,"labels":labels,"ambiguous":ambiguous,"engine":tool,"line_pages":pages}


class TexPreview:
    info=ComponentInfo("source.preview","1",("source.preview",))

    def execute(self,task,context):
        result={"origin":"reading-copy","records":{},"labels":{},"ambiguous":[],"pages":[],
                "authority":"navigation_only","source_sha256":load_json(context.run/"bindings.json")["source"]["sha256"]}
        try:
            generated,info=compile_mirror(context)
            result.update(info,compiled=True)
            pdf=context.work/"reading-copy.pdf"
            shutil.copyfile(generated,pdf)
            result.update(pdf=pdf.name,pdf_sha256=file_sha256(pdf))
        except (OSError,ValueError) as exc:
            result.update(compiled=False,reason=str(exc)[:400])
            pdf=None
            if context.config.get("pdf"):
                pdf=inside(context.run/"inputs/manuscript",context.config["pdf"])
                result.update(supplied_pdf=context.config["pdf"],pdf_sha256=file_sha256(pdf))
        if pdf is not None and shutil.which("pdftoppm"):
            try:
                pages=context.work/"images"
                pages.mkdir()
                execute(["pdftoppm","-scale-to","1280","-png",str(pdf),str(pages/"page")],
                        context.work,context.work/"render",timeout=min(120,context.config["command_timeout_seconds"]),
                        cancelled=context.cancelled)
                result["pages"]=[str(p.relative_to(context.work)) for p in sorted(pages.glob("page-*.png"))]
            except (OSError,ValueError) as exc:
                result["render_error"]=str(exc)[:400]
        write_json(context.work/"number-index.json",result)
        context.emit("tex_preview",{"compiled":result["compiled"],"labels":len(result["labels"]),
                                    "pages":len(result["pages"]),"ambiguous":result["ambiguous"]})
        return Result(result)


def numbered_nodes(nodes,preview):
    """Only exact and unique links. Inferred static counters remain visibly provisional."""
    hints=preview.get("records",{})
    labels=preview.get("labels",{})
    by_id={(r["node"],r["part"]):r for r in hints.values() if r.get("node")}
    result=[]
    for node in nodes:
        link=by_id.get((node["id"],"statement")) or labels.get(node.get("tex_label"))
        if link and link["number"] and SIMPLE_NUMBER.fullmatch(link["number"]) and node.get("provisional"):
            node={**node,"printed_number":link["number"],"number_basis":"aux"}
        result.append(node)
    return result
