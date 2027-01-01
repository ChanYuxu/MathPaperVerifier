"""Build the local-file Verifier reader from a frozen export's evidence."""

from base64 import b64encode
from collections import defaultdict
from functools import cache
from gzip import compress
from html import escape
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
from tempfile import TemporaryDirectory

from source_display import (compiled_project_sources, frozen_bytes, lean_project_presentation, node_presentations,
                            pdf_page_geometry, pdf_source_view, sha, supplemental_lean_sources)
from verification_report import _json, _mapping, _array, render_verification_report, review_view, source_order
from verifier_local_evidence import BLOB_ID, PREFIX as LOCAL_EVIDENCE, enabled as lazy_evidence_enabled
from verifier_monitor import built_modules, clean_output
from verifier_phase_metrics import ATTACHMENT as PHASE_METRICS_ATTACHMENT

WEB = Path(__file__).resolve().parent.parent / "web"
LOCAL_IMPORT = re.compile(r"""^import[^\n'"]*['"]\./([a-z][a-z0-9-]*\.js)['"]""", re.M)
READER_POLICY = ("default-src 'none'; script-src 'unsafe-inline' blob:; style-src 'unsafe-inline'; "
                 "font-src data:; img-src data: blob:; connect-src blob:; frame-src blob: about:; form-action 'none'")
MODULES_TAG = '<script type="application/json" id="offline-reader-modules">'


def build_offline_report(run, state, subject, report, assessment, index, evidence, impact, *, delivery=None,
                         attachments=()):
    from verification_review_edits import reviewed_mappings

    audit = render_verification_report(
        report, assessment, run_id=state["id"], input_sha256=state["input"]["sha256"],
        synthetic=state.get("synthetic", False), impact=impact, source_evidence=evidence)
    mappings = reviewed_mappings(assessment, (delivery or {}).get("status"))
    data = reader_data(run, state, subject, report, assessment, index, evidence, impact, mappings=mappings)
    if delivery:
        data["delivery"] = delivery
        data["role_data"]["delivery"] = delivery
        if mappings:
            data["role_data"]["reviewed_source_mappings"] = mappings
    if report.get("source_review_edits"):
        from verification_review_edits import linked_edits
        edits = linked_edits(run, state, report)
        rows = data["role_data"]["source_edit_records"] = []
        for aid, row in edits.items():
            entry = state["artifacts"][aid]
            file = file_rows(entry["path"], entry["files"])[0]
            path = file["path"]
            raw = frozen_bytes(run, file, limit=file["bytes"])
            if path not in data["offline"]["files"]:
                data["files"].append(file)
                data["offline"]["files"][path] = {"text": raw.decode("utf-8")}
            outcome = assessment.get("source_review_edits", {}).get(aid)
            rows.append({**row, "path": path, "outcome": {
                "status": (delivery or {}).get("status", "interim"), **outcome} if outcome else None})
    for path in attachments:
        raw = path.read_bytes()
        name = path.name
        data["files"].append({"path": name, "name": name, "group": "export", "sha256": sha(raw), "bytes": len(raw)})
        if path.suffix == ".zip":
            data["offline"]["files"][name] = {"base64": encode(raw), "type": "application/zip"}
            data["role_data"]["lean_zip"] = name
        else:
            data["offline"]["files"][name] = {"text": raw.decode("utf-8")}
            data["role_data"][path.stem.replace("-", "_") + "_path"] = name
            if name == PHASE_METRICS_ATTACHMENT:
                data["role_data"]["phase_metrics"] = json.loads(raw)
    return render_offline_report(data, audit)


def file_rows(prefix, entries, group="artifact"):
    return [{"path": prefix + "/" + name, "name": PurePosixPath(name).name, "group": group, **info}
            for name, info in entries.items()]


def encode(raw):
    return b64encode(raw).decode("ascii")


def pdf_images(raw, directory):
    directory.mkdir()
    source = directory / "source.pdf"
    source.write_bytes(raw)
    count, sizes = pdf_page_geometry(source)
    subprocess.run(
        ["pdftoppm", "-scale-to", "1400", "-jpeg", str(source), str(directory / "page")],
        check=True, capture_output=True, timeout=max(25, count * 25))
    pages = {int(path.stem.split("-")[-1]): path for path in directory.glob("page-*.jpg")}
    if not count or set(pages) != set(range(1, count + 1)):
        raise ValueError("PDF rendering did not produce every numbered page.")
    return {"page_sizes": sizes, "images": [encode(pages[i].read_bytes()) for i in range(1, count + 1)]}


def registered_spans(value):
    if isinstance(value, dict):
        if isinstance(value.get("path"), str) and isinstance(value.get("file_sha256"), str):
            yield value
        for child in value.values():
            yield from registered_spans(child)
    elif isinstance(value, list):
        for child in value:
            yield from registered_spans(child)


def reader_data(run, state, subject, report, assessment, index, evidence, impact, *, mappings=()):
    from research import artifact_json
    from verification_interface import phase_records, workbench_interfaces

    nodes = sorted(_array(report.get("nodes")),
                   key=lambda node: source_order(_mapping(node), str(_mapping(node).get("id", ""))))
    report = {**report, "nodes": nodes}
    records, contents, compressed, notices = {}, {}, {}, []
    deferred = {}
    artifacts = state["artifacts"]
    project = artifacts.get(report.get("project_artifact")) if isinstance(report.get("project_artifact"), str) else None
    project_files = file_rows(project["path"], project["files"]) if project else []
    originals = file_rows("input", state["input"]["files"], "input")
    source_id = report.get("source_presentation_artifact")
    source_packet = artifacts.get(source_id) if isinstance(source_id, str) else None
    source_files = file_rows(source_packet["path"], source_packet["files"]) if source_packet else []
    default_sources = source_files + originals + project_files
    all_files = {row["path"]: row for row in default_sources}
    supplemental = supplemental_lean_sources(run, state, report)
    all_files.update(supplemental)

    def text_file(raw, digest, compact):
        if compact and len(raw) > 64 * 1024:
            if digest not in compressed:
                compressed[digest] = encode(compress(raw, compresslevel=6, mtime=0))
            return {"gzip": digest}
        return {"text": raw.decode("utf-8")}

    def include(row, *, compact=False, defer=False):
        try:
            raw = frozen_bytes(run, row, limit=row["bytes"])
            suffix = Path(row["path"]).suffix.lower()
            binary = {".pdf": "application/pdf", ".png": "image/png"}
            if defer:
                digest = row["sha256"]
                if digest not in deferred:
                    deferred[digest] = encode(compress(raw, compresslevel=6, mtime=0))
                contents[row["path"]] = {"deferred": digest}
            elif suffix in binary:
                contents[row["path"]] = {"base64": encode(raw), "type": binary[suffix]}
            else:
                contents[row["path"]] = text_file(raw, row["sha256"], compact)
            records[row["path"]] = row
            return raw
        except (OSError, ValueError):
            return None

    def include_json(path, value):
        raw = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        contents[path] = text_file(raw, sha(raw), True)
        records[path] = {"path": path, "name": PurePosixPath(path).name, "group": "export"}

    def saved_json(row):
        raw = include(row, compact=True)
        try:
            return _mapping(json.loads(raw)) if raw is not None else {}
        except ValueError:
            return {}

    interfaces = {}
    graph_id = report.get("source_graph_artifact", subject)
    if isinstance(graph_id, str) and phase_records(state, graph_id):
        try:
            graph = artifact_json(run, state, graph_id, unique_keys=True)
            interfaces = workbench_interfaces(state, graph_id, graph, report.get("project_artifact"),
                                              verified=assessment.get("interface_checks", []))
            paths = {row[field] for row in interfaces.values()
                     for field in ("translation_path", "review_path") if field in row}
            for aid, item in artifacts.items():
                if any(path.startswith(item["path"] + "/") for path in paths):
                    for row in file_rows(item["path"], item["files"]):
                        include(row, compact=True)
        except (OSError, KeyError, ValueError, TypeError) as exc:
            notices.append("主干证据无法读取：" + str(exc))

    presentations, pdfs = {}, {}
    groups = defaultdict(list)
    statements = _mapping(_mapping(evidence).get("statements"))
    registered_files, local_evidence, examined = {}, set(), set()
    for span in registered_spans(evidence):
        aid = span.get("artifact")
        if isinstance(aid, str) and aid not in examined and aid in artifacts:
            examined.add(aid)
            artifact = artifacts[aid]
            all_files.update((row["path"], row) for row in file_rows(artifact["path"], artifact["files"]))
        row = all_files.get(span["path"])
        if row and row["sha256"] == span["file_sha256"]:
            registered_files[row["path"]] = row
            if str(span.get("file", "")).startswith(LOCAL_EVIDENCE):
                local_evidence.add(row["path"])
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get("id"), str):
            continue
        binding = node.get("source_artifact")
        if not isinstance(binding, str):
            bound = [span.get("artifact") for span in _array(statements.get(node["id"]))
                     if isinstance(span, dict) and span.get("sha256") == node.get("source_excerpt_sha256")
                     and span.get("file_sha256") == node.get("source_sha256")]
            binding = bound[0] if len(bound) == 1 and isinstance(bound[0], str) else None
        groups[binding].append(node)

    with TemporaryDirectory(prefix="pmr-offline-reader-") as temporary:
        cache = Path(temporary)
        for binding, selected in groups.items():
            selected_artifact = artifacts.get(binding)
            sources = default_sources if binding is None else []
            if selected_artifact:
                sources = file_rows(selected_artifact["path"], selected_artifact["files"])
            all_files.update((row["path"], row) for row in sources)
            # Source selection and Lean file selection are independent. A source
            # packet cannot replace files in the selected Lean project.
            candidates = {row["path"]: row for row in sources if row["path"].lower().endswith((".tex", ".pdf"))}
            edition = _mapping(_mapping(evidence).get("contract")).get("edition")
            if edition and binding is None:
                for key in ("tex", "pdf"):
                    path = edition[key]["path"]
                    if path in registered_files:
                        candidates[path] = registered_files[path]
            candidates.update((row["path"], row) for row in project_files if row["path"].endswith(".lean"))
            found = node_presentations(run, {"report": {"nodes": selected}, "source_evidence": evidence},
                                       list(candidates.values()), cache, supplemental=supplemental)
            for node in selected:
                view = found.get(node["id"])
                if view is None:
                    continue
                pdf_source_view(node, view, all_files, _array(statements.get(node["id"])))
            presentations.update(found)

        lean_project = lean_project_presentation(run, project, all_files)
        lean_project["modules"] = [module for module in lean_project["modules"]
                                   if include(all_files[module["path"]]) is not None]
        paths = {view.get("source_file") for view in presentations.values()}
        paths.update(view.get("pdf_file") for view in presentations.values())
        for path in sorted(p for p in paths if p in all_files):
            row = all_files[path]
            raw = include(row)
            if raw is None:
                notices.append("当前归档无法读取 " + row["name"] + "。")
            elif path.lower().endswith(".pdf") and row["sha256"] not in pdfs:
                try:
                    pdfs[row["sha256"]] = pdf_images(raw, cache / ("pages-" + row["sha256"]))
                except (OSError, ValueError, subprocess.SubprocessError):
                    notices.append("未能生成 " + row["name"] + " 的连续页图，可下载原 PDF。")
        for path, row in sorted(registered_files.items()):
            if path not in records and include(row, compact=True, defer=path in local_evidence) is None:
                notices.append("当前归档无法读取 " + row["name"] + "。")
        for path in {s["path"] for view in presentations.values() for s in view.get("supplemental_snippets", [])}:
            if include(supplemental[path], compact=True) is None:
                notices.append("当前归档无法读取 " + supplemental[path]["name"] + "。")

        for position in mappings:
            pdf = position["mapping"]["pdf"]
            if pdf["path"] not in records:
                aid, file = pdf["artifact"], pdf["file"]
                prefix, snapshot = (artifacts[aid]["path"], artifacts[aid]) if aid else ("input", state["input"])
                row = file_rows(prefix, {file: snapshot["files"][file]}, "artifact" if aid else "input")[0]
                raw = include(row)
                if raw is None:
                    raise ValueError("The corrected PDF is unavailable in the frozen delivery.")
            if pdf["sha256"] not in pdfs:
                row = records[pdf["path"]]
                raw = frozen_bytes(run, row, limit=row["bytes"])
                pdfs[pdf["sha256"]] = pdf_images(raw, cache / ("pages-" + pdf["sha256"]))

    for view in presentations.values():
        for key in ("snippets", "supporting_snippets", "supplemental_snippets"):
            if key in view:
                original = view[key]
                view[key] = [snippet for snippet in original
                             if records.get(snippet["path"], {}).get("sha256") == snippet["sha256"]]
                if key == "snippets" and len(view[key]) != len(original):
                    view["declarations_complete"] = False
        if view.get("pdf_file") not in records:
            view.pop("pdf_file", None)
        pdf = pdfs.get(view.get("pdf_sha256"))
        regions = []
        if pdf:
            for region in view["regions"]:
                page = region["page"]
                if 1 <= page <= len(pdf["images"]):
                    size = region.get("page_size") or pdf["page_sizes"][page - 1]
                    if size:
                        regions.append({**region, "page_size": size})
        view["regions"] = regions

    command_ids = set()
    review_ids = set()
    for item in [report, *[node for node in nodes if isinstance(node, dict)]]:
        command_ids.update(value for key in ("commands", "project_commands")
                           for value in _mapping(item.get(key)).values() if isinstance(value, str))
        review_ids.update(item[key] for key in ("review_id", "inventory_review_id", "graph_review_id", "step5_review_id")
                          if isinstance(item.get(key), str))
        fidelity = _mapping(item.get("lean_proof_fidelity")).get("review_id")
        if isinstance(fidelity, str):
            review_ids.add(fidelity)

    commands, reviews = [], []
    builds = {cid for kind, cid in _mapping(report.get("project_commands")).items()
              if kind in {"lean-project-build", "lean-clean-build"} and isinstance(cid, str)}
    logged_modules = defaultdict(set)
    for cid, command in state["commands"].items():
        if cid not in command_ids:
            continue
        for row in file_rows(command["path"], command["files"], "command"):
            if row["name"] == "receipt.json":
                receipt = saved_json(row)
                if receipt.get("id") == cid:
                    commands.append(receipt)
            elif row["name"] in {"stdout.txt", "stderr.txt"}:
                raw = include(row, compact=True)
                if raw is not None and cid in builds:
                    logged_modules[cid].update(built_modules(clean_output(raw.decode("utf-8", errors="replace"))))
    for aid, artifact in artifacts.items():
        if (artifact["kind"] == "review" and
                (aid in review_ids or artifact.get("metadata", {}).get("subject_id") == subject)):
            rows = file_rows(artifact["path"], artifact["files"], "review")
            if len(rows) == 1 and rows[0]["name"].endswith(".json"):
                value = saved_json(rows[0])
                if value:
                    reviews.append(review_view(artifact, value))

    catalog = report.get("declaration_catalog_artifact")
    if isinstance(catalog, str) and catalog in artifacts:
        artifact = artifacts[catalog]
        rows = file_rows(artifact["path"], artifact["files"])
        if len(rows) == 1 and rows[0]["name"].endswith(".json"):
            include(rows[0], compact=True, defer=bool(local_evidence) and lazy_evidence_enabled(state))

    relocation = _mapping(report.get("layout_revision"))
    for key in ("independent_review_artifact", "recheck_artifact", "comparison_artifact"):
        aid = relocation.get(key)
        if isinstance(aid, str) and aid in artifacts:
            rows = file_rows(artifacts[aid]["path"], artifacts[aid]["files"])
            if len(rows) == 1 and rows[0]["name"].endswith(".json"):
                include(rows[0], compact=True)

    include_json("correspondence.json", index)
    if impact:
        include_json("change-impact.json", impact)
    if evidence:
        include_json("source-evidence.json", evidence)
    records["audit"] = {"path": "audit", "name": "核验报告", "group": "export"}

    return {
        "run": {"key": state["id"], "title": state["title"], "synthetic": bool(state.get("synthetic")),
                "human_review": assessment.get("human_review", "pending")},
        "role_data": {"report": report, "current_artifact": subject,
                      "subject_sha256": artifacts[subject]["sha256"], "current_is_exported": True,
                      "interfaces": interfaces,
                      "compiled_project_sources": compiled_project_sources(
                          project, report.get("project_commands"), commands, subject,
                          read_built=lambda cid, modules: logged_modules.get(cid, set()) & modules),
                      "interface_workflow": bool(interfaces) or (not state.get("synthetic")
                          and "verification_interface.py" in state.get("rules", {}).get("files", {})),
                      "html": "audit", "correspondence": "correspondence.json",
                      "change_impact": impact or None,
                      "change_impact_path": "change-impact.json" if impact else None,
                      "source_evidence": evidence or None,
                      "source_evidence_path": "source-evidence.json" if evidence else None,
                      "verification_task": assessment.get("verification_task")},
        "assessment": assessment, "commands": commands, "reviews": reviews, "events": [],
        "presentation": {"nodes": presentations, "lean_project": lean_project, "tex_macros": {}},
        "files": list(records.values()),
        "offline": {"files": contents, "compressed": compressed, "pdfs": pdfs, "notices": notices,
                    "deferred": deferred},
    }


def reader_modules():
    modules, pending = {}, ["verifier-offline.js"]
    while pending:
        name = pending.pop()
        if name in modules:
            continue
        source = (WEB / name).read_text(encoding="utf-8")
        modules[name] = source
        pending.extend(LOCAL_IMPORT.findall(source))
    return modules


@cache
def reader_math_assets():
    vendor = WEB / "vendor" / "katex"

    def font_url(match):
        font = b64encode((vendor / "fonts" / match[1]).read_bytes()).decode("ascii")
        return f"url(data:font/woff2;base64,{font})"

    css = re.sub(r"url\(fonts/([\w-]+\.woff2)\)", font_url, (vendor / "katex.min.css").read_text(encoding="utf-8"))
    scripts = "\n".join(f"<script>{(vendor / name).read_text(encoding='utf-8')}</script>"
                        for name in ("katex.min.js", "contrib/auto-render.min.js"))
    return css, scripts


def render_offline_report(data, audit):
    offline = {**data["offline"]}
    deferred = offline.pop("deferred", {})
    data = {**data, "offline": offline}
    lazy_blobs = "\n".join(f'<script type="application/octet-stream" id="{BLOB_ID}{digest}">{packed}</script>'
                           for digest, packed in sorted(deferred.items()))
    head, _, body = audit.partition("</head><body>")
    audit_body = head.split("<head>", 1)[1] + body.removesuffix("</body></html>")
    title = escape(str(data["role_data"]["report"].get("title") or data["run"]["title"]))
    label = "Verifier · 离线核验报告" + (" · 测试数据" if data["run"]["synthetic"] else "")
    css = "\n".join((WEB / name).read_text(encoding="utf-8")
                    for name in ("styles.css", "workbench.css", "verifier-offline.css"))
    math_css, math_scripts = reader_math_assets()
    loader = (WEB / "verifier-offline-loader.js").read_text(encoding="utf-8")
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{READER_POLICY}">
<title>{title} · Verifier</title><style>{css}\n{math_css}</style>{math_scripts}</head>
<body class="verifier-task-page offline-verifier">
<div class="shell"><main id="main">
<header class="offline-header"><div><span class="eyebrow">{label}</span><h1>{title}</h1></div>
<div class="offline-header-actions">
<button type="button" class="button secondary small" data-offline-annotations aria-haspopup="dialog">审阅批注<small></small></button>
<button type="button" class="button secondary small" data-file="audit">完整核验报告</button></div></header>
<div id="tab-content"><p class="empty" id="offline-loading">正在打开已归档的阅读界面…</p></div>
<noscript><p class="notice">阅读界面需要浏览器启用 JavaScript。导出目录内也保存了原文、Lean 工程与对应索引。</p></noscript>
</main></div>
<dialog id="offline-file" aria-labelledby="offline-file-title"><div class="offline-dialog-head"><h2 id="offline-file-title"></h2>
<a class="button secondary small" data-offline-download download>下载</a>
<button type="button" class="button secondary small" aria-label="关闭预览" data-offline-close>关闭</button></div>
<div data-offline-content></div></dialog>
<dialog id="offline-annotations" aria-labelledby="offline-annotations-title">
<div class="offline-dialog-head"><h2 id="offline-annotations-title">审阅批注</h2>
<button type="button" class="button secondary small" aria-label="关闭批注" data-note-close>关闭</button></div>
<div class="offline-annotations-body">
<div class="offline-annotation-fields"><div><label for="offline-note-target">批注位置</label>
<select id="offline-note-target"></select></div>
<div><label for="offline-note-state">跟进状态</label><select id="offline-note-state">
<option value="open">待跟进</option><option value="resolved">已处理</option></select></div></div>
<label for="offline-note-text">批注内容</label><textarea id="offline-note-text" rows="6" autofocus></textarea>
<div class="offline-annotation-actions">
<a class="button secondary small" data-note-jump hidden>定位条目</a>
<button type="button" class="button secondary small" data-note-delete disabled>删除批注</button>
<button type="button" class="button secondary small" data-note-import>导入 JSON</button>
<button type="button" class="button secondary small" data-note-export>导出 JSON</button>
<input type="file" accept=".json,application/json" data-note-file hidden></div>
<p class="note" data-note-storage role="status"></p><p class="note" data-note-message role="status" hidden></p>
</div></dialog>
<template id="offline-audit">{audit_body}</template>
<script type="application/json" id="offline-reader-data">{_json(data)}</script>
{lazy_blobs}
{MODULES_TAG}{_json(reader_modules())}</script>
<script>{loader}</script>
</body></html>
"""
