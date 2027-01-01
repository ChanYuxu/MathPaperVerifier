"""Reader navigation for an unreviewed handoff. No candidate mapping is a mathematical receipt."""
from collections import Counter

from ..core.contracts import ContractError, digest, load_json, require
from ..core.files import inside, tree_manifest, verify_tree, file_sha256, read_json_at
from ..core.policy import data, payload_path


def prior_graph(run, saved, value):
    """During rework, use only the exact last committed same-intake map shown in the graph."""
    from ..components.inventory_delta import previous_inventory
    if "intake" not in saved or not (run / "graphs/current.json").is_file():
        return {}
    view = read_json_at(run, "graphs/current.json")
    prior = previous_inventory(run, saved["intake"])
    if not prior or prior["attempt"] != view.get("attempt"):
        return {}
    nodes = prior["data"]["nodes"]
    require(nodes == view.get("nodes") and digest([view.get("source"), nodes]) == view.get("version"),
            "Prior display graph does not match its sealed inventory.")
    value["navigation_previous"] = {"attempt": prior["attempt"], "version": view["version"],
                                    "approval": False}
    return prior["data"]


def read_candidate(saved, inventory, value):
    key = "candidate_snapshot"
    record = data(saved, key)
    if not record.get("project"):
        return
    project = payload_path(saved, key, record["project"])
    manifest = tree_manifest(project)
    require(digest(manifest) == record["manifest"], "Submitted candidate changed during reading.")
    value["lean_files"] = {n: inside(project, n).read_text(errors="replace") for n in manifest if n.endswith(".lean")}
    value["candidate_only"] = True
    files = saved[key]["manifest"]["files"]

    def fetch(name):
        file = payload_path(saved, key, name)
        reference = files[name]
        require(file_sha256(file) == reference["sha256"] and file.stat().st_size == reference["bytes"],
                "Candidate correspondence no longer matches its manifest.")
        return load_json(file)

    if {"declarations.json","candidate-map.json","working-graph.json"} <= files.keys():
        index, mapping, graph = (fetch(n) for n in ("declarations.json","candidate-map.json","working-graph.json"))
        require(digest(index) == record.get("index_sha256") and graph["version"] == record.get("working_version"),
                "Candidate graph or declaration index changed.")
        value["mappings"] = locate(graph["nodes"], mapping, index, inventory.get("nodes",[]), value["lean_files"])
        if (inventory.get("nodes") and "intake" in saved and not record.get("external")
                and record.get("source") == saved["intake"]["manifest"]["sha256"]):
            # An early author may already have annotated unnumbered definitions
            # added to the inventory after the sparse TeX backbone was frozen.
            # Resolve the markers only on this exact snapshot. The result is
            # reader navigation, never a change to the formal map or its coverage.
            from .candidate import capture_names
            from ..components.author_capture import capture
            from pathlib import Path
            try:
                annotated = capture(Path(saved[key]["artifact"]),inventory)
            except ContractError:
                require(digest(tree_manifest(project)) == record["manifest"], "Candidate changed during marker capture.")
                value["marker_navigation_unavailable"] = True
                return
            require(annotated["project_sha256"]==record["manifest"], "Candidate changed during marker capture.")
            reserved = set(mapping) | {row["node"] for row in value["mappings"]}
            labels = {row["tex_label"] for row in graph["nodes"]
                      if row.get("tex_label") and row["id"] in mapping}
            active = [row for row in inventory["nodes"]
                      if row["id"] not in reserved and row.get("tex_label") not in labels]
            links = locate(active,capture_names(annotated["index"]["nodes"]),index,[],value["lean_files"])
            value["mappings"].extend({**link,"binding":"author_marker"} for link in links)
            value["candidate_steps"] = step_links(annotated["index"].get("steps", []), index,
                                                   inventory, value["mappings"], value["lean_files"])


def step_links(markers, declarations, inventory, mappings, lean):
    """A current step ID, marker and exact compiler span are all required for navigation."""
    mapped = {link["node"] for link in mappings if link.get("provisional")}
    source = {(n["id"],step["id"]) for n in inventory.get("nodes",[]) if n["id"] in mapped
              for step in n.get("proof_steps",[])}
    counts = Counter((row["node"],row["step"]) for row in markers)
    lengths = {name:len(text.splitlines()) for name,text in lean.items()}
    links = []
    for row in markers:
        key = (row["node"],row["step"])
        names = row.get("declarations") or []
        if key not in source or counts[key]!=1 or len(names)!=1:
            continue
        decl = declarations.get(names[0],{})
        path = decl.get("source_file")
        span = decl.get("source_range") or []
        if (not decl.get("is_proof") or decl.get("unsafe") or decl.get("partial")
                or path!=row.get("file") or path not in lengths or len(span)!=4
                or any(type(k) is not int for k in [*span,row.get("start_line"),row.get("end_line")])
                or not 1<=span[0]<=row["start_line"]<=row["end_line"]<=span[2]-(span[3]==0)<=lengths[path]):
            continue
        links.append({k:row[k] for k in ("node","step","file","start_line","end_line","declarations")} |
                     {"provisional": True})
    return links


def locate(backbone, mapping, index, inventory, lean):
    labels = Counter(n.get("tex_label") for n in backbone)
    actual = Counter(n.get("tex_label") for n in inventory)
    rebound = {n["tex_label"]: n for n in inventory if n.get("tex_label") and actual[n["tex_label"]]==1}
    result = []
    for n in backbone:
        label = n.get("tex_label")
        target = n
        if inventory:
            if not label or labels[label]!=1 or label not in rebound:
                continue
            target = rebound[label]
            if target["kind"]!=n["kind"] or target["source"]["file"]!=n["source"]["file"]:
                continue
        refs = mapping.get(n["id"],[])
        refs = [refs] if isinstance(refs,str) else refs
        if not isinstance(refs,list) or not refs or not all(isinstance(k,str) and k in index for k in refs):
            continue
        def location(name, prefix):
            row=index[name]
            span, module = row.get("source_range"), row.get("source_file")
            if not (module in lean and isinstance(span,list) and len(span)==4 and all(type(x) is int for x in span)):
                return {}
            end = span[2] - (span[3]==0)
            if not (1<=span[0]<=end<=len(lean[module].splitlines())):
                return {}
            return {prefix+"file":module, prefix+"start_line":span[0], prefix+"end_line":end}

        statement = next((k for k in refs if not index[k].get("is_proof")),refs[0])
        proofs = [k for k in refs if index[k].get("is_proof")]
        proof = proofs[0] if len(proofs)==1 and n["kind"] not in {"definition","construction"} else None
        head = location(statement,"")
        if head and (not proof or (tail:=location(proof,"proof_"))):
            result.append({"node":target["id"], "statement":statement, "proof":proof, **head,
                           **(tail if proof else {}), "provisional":True})
    return result


def refresh_navigation(run):
    """Opt-in compatibility renderer for old TeX receipts. Never write to a run."""
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from types import SimpleNamespace
    from ..components.tex_preview import TexPreview
    from ..core.store import Store

    run = Path(run).resolve(strict=True)
    bindings, config = load_json(run / "bindings.json"), load_json(run / "request.json")
    require(digest(config) == bindings["request_sha256"] and config["source_mode"] == "tex",
            "A matching TeX run is required to refresh reading anchors.")
    saved = Store(run).completed(only={"tex_preview"})
    require("tex_preview" in saved, "No frozen reading copy is available.")
    record = saved["tex_preview"]
    frozen = data(saved, "tex_preview")
    require(frozen.get("compiled") and frozen.get("pages") and frozen["source_sha256"] == bindings["source"]["sha256"],
            "The reading copy is unavailable or belongs to another source.")
    files = record["manifest"]["files"]
    require(digest(files) == record["manifest"]["sha256"]
            and file_sha256(payload_path(saved,"tex_preview","component-result.json"))
            == files["component-result.json"]["sha256"]
            and load_json(payload_path(saved,"tex_preview","component-result.json")) == record["result"],
            "The original TeX receipt changed.")
    verify_tree(run/"inputs/manuscript", bindings["source"])
    with TemporaryDirectory(prefix="mpv-navigation-") as tmp:
        work = Path(tmp).resolve()
        ctx = SimpleNamespace(run=run, work=work, config=config, cancelled=lambda:False, emit=lambda *_:None)
        new = TexPreview().execute(None,ctx).data
        require(new.get("compiled") and new.get("line_pages") and new["pdf_sha256"] == frozen["pdf_sha256"]
                and new["pages"] == frozen["pages"], "Reading copy or page structure changed. No new anchors applied.")
        for name in [frozen["pdf"], *frozen["pages"]]:
            require(file_sha256(payload_path(saved,"tex_preview",name)) == files[name]["sha256"]
                    == file_sha256(inside(work,name)), "A frozen reading page differs from the reproduction.")
        return {"authority":"navigation_only", "preview_sha256":record["manifest"]["sha256"],
                "pdf_sha256":frozen["pdf_sha256"], "line_pages":new["line_pages"]}


def attach_navigation(value, supplement):
    if supplement is None:
        return
    preview = value.get("tex_preview", {})
    require(supplement["authority"] == "navigation_only"
            and value.get("evidence_bindings",{}).get("tex_preview",{}).get("sha256") == supplement["preview_sha256"]
            and preview.get("pdf_sha256") == supplement["pdf_sha256"], "Navigation version changed.")
    preview.update(line_pages=supplement["line_pages"], navigation_refresh=digest(supplement))
