"""Version-bound, allowlisted downloads. No dispatch, session transcripts or user settings."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
import json
import os
import re

from ..core.contracts import digest, load_json, require, write_json
from ..core.files import inside, snapshot_copy, tree_manifest, verify_tree, file_sha256, read_json_at

PUBLIC = ("report.html", "lean-project.zip", "verification.zip", "REPRODUCE.md", "release.json")
EVIDENCE = ("assessment.json", "source-evidence.json", "correspondence.json", "change-impact.json",
            "review-records.json", "interface-revisions.json", "graphs/source.json", "graphs/backbone.json",
            "graphs/alignment.json", "reproduction.json", "phase-metrics.json", "report-display.json",
            "acceptance.json")
PRIVATE_KEYS = frozenset({"env", "environment_variables", "access_token", "api_key", "authorization", "password",
                          "cookie", "session_id", "additional_sessions", "prior_producers", "raw_prompt",
                          "refresh_token", "private_key", "executable", "thread_id", "backend_session"})
PROHIBITED = re.compile(r"(?i)(^|/)(?:\.env(?:\..+)?|auth\.json|credentials(?:\.json)?|id_rsa|\.netrc|\.npmrc|[^/]+\.(?:key|p12|pem))$")


def public_data(data):
    """Drop execution identities while preserving mathematical evidence and actual usage counts."""
    if isinstance(data, dict):
        return {k:public_data(v) for k,v in data.items() if k.lower() not in PRIVATE_KEYS}
    if isinstance(data, (list,tuple)):
        return [public_data(v) for v in data]
    return data


def _bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",",":"), allow_nan=False)+"\n").encode()


def safe_names(names):
    for name in names:
        require(not PROHIBITED.search(name), f"Private file cannot be published: {name}")


def _zip(path, parts):
    with ZipFile(path, "x", compression=ZIP_DEFLATED) as archive:
        for name, content in sorted(parts.items()):
            entry = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            entry.compress_type = ZIP_DEFLATED
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, content)
    with ZipFile(path) as archive:
        require(archive.namelist() == sorted(parts) and all(archive.read(k) == v for k,v in parts.items()),
                "Downloaded evidence would differ from the published snapshot.")


def candidate_zip(root, record):
    # A candidate has no portability or reproduction claim. Include only the project and its exact boundary.
    folder = root/"project"
    actual = tree_manifest(folder)
    require(digest(actual) == record["manifest"], "Candidate changed before publication.")
    selected = {n for n in actual if n.endswith(".lean") or n in {"lakefile.toml", "lean-toolchain",
                "lake-manifest.json", "task.json"}}
    parts = {"project/"+name:inside(folder, name).read_bytes() for name in selected}
    for name in ("working-graph.json", "candidate-map.json", "declarations.json"):
        if (root/name).is_file():
            parts[name] = (root/name).read_bytes()
    parts["candidate.json"] = _bytes({**record, "kind":"working-copy", "independent_review":False,
                                      "portable_build_verified":False, "omitted_files":sorted(actual.keys()-selected)})
    _zip(root/"candidate.zip", parts)
    return file_sha256(root/"candidate.zip")


def evidence_parts(root, request_hash):
    parts = {name:_bytes(public_data(read_json_at(root, name))) for name in EVIDENCE}
    # Selected structured result summaries only. Raw evidence logs stay in the local, frozen delivery.
    reader = load_json(root/"reader-data.json")
    keys = ("evidence_bindings", "machine_checks", "citations", "citation_materials", "literature", "historical_receipts",
            "certificates", "project_changes", "tex_preview", "source_change_plan", "revision_review", "edition_review", "repairs")
    parts["verification.json"] = _bytes(public_data({key:reader[key] for key in keys if key in reader}))
    parts["manifest.json"] = _bytes({"schema":"mpv-evidence/1","request_sha256":request_hash,
        "members":{name:sha256(content).hexdigest() for name,content in parts.items()},
        "report_sha256":file_sha256(root/"report.html"),
        "project_sha256":file_sha256(root/"lean-project.zip")})
    return parts


def release_record(root, request_hash):
    return {"schema":"mpv-publication/1", "request_sha256":request_hash,
            "files":{name:{"sha256":file_sha256(root/name), "bytes":(root/name).stat().st_size}
                     for name in PUBLIC if name != "release.json"},
            "display":load_json(root/"report-display.json")["status"],
            "verdict":load_json(root/"assessment.json")["status"], "human_review":"pending"}


def publish_bundle(root, request_hash):
    _zip(root/"verification.zip", evidence_parts(root, request_hash))
    write_json(root/"release.json", release_record(root, request_hash))


def verify_bundle(root, request_hash):
    require(load_json(root/"release.json") == release_record(root, request_hash), "Release manifest mismatch.")
    expected = evidence_parts(root,request_hash)
    with ZipFile(root/"verification.zip") as archive:
        require(archive.namelist()==sorted(expected) and all(archive.read(k)==v for k,v in expected.items()),
                "Evidence archive differs from the checked source records.")
    display = load_json(root/"report-display.json")
    require(display["report_sha256"]==file_sha256(root/"report.html"),
            "Browser observation belongs to another report.")
    if display["status"]=="passed":
        observation=read_json_at(root, display["observation"])
        execution=read_json_at(root, display["receipt"])
        require(execution.get("exit_code")==0 and observation.get("status")=="passed"
                and all(display.get(k)==v for k,v in observation.items()),
                "The browser check did not actually pass.")
    else:
        require(display["status"]=="unavailable", "A failed browser check cannot be published.")


def verified_file(record, name):
    require(name in (*PUBLIC,"candidate.zip"), "No public download for this file.")
    path = inside(Path(record["artifact"]),name)
    check = record["manifest"]["files"].get(name)
    require(check and check["sha256"]==file_sha256(path) and path.stat().st_size==check["bytes"],
            "Download bytes differ from the committed artifact.")
    return path


def export_run(run, target, *, snapshot=False, refresh_navigation=False):
    from ..core.store import Store
    from ..presentation import projection, page
    from ..readmodel import reader_data, selection

    run = Path(run).resolve(strict=True)
    target = Path(target).resolve()
    require(not target.exists() and not target.is_relative_to(run), "Export outside the run into a new directory.")
    target.parent.mkdir(parents=True,exist_ok=True)
    require(snapshot or not refresh_navigation, "A checked release cannot be rewritten.")
    from .navigation import refresh_navigation as render_index, attach_navigation
    supplement = render_index(run) if refresh_navigation else None
    saved = Store(run).completed(only={"delivery","candidate_snapshot"})
    with TemporaryDirectory(dir=target.parent,prefix=".mpv-export-") as tmp:
        output = Path(tmp)/"release"
        output.mkdir()
        if snapshot:
            verdict = "interim"
            view = projection(run)
            reader = reader_data(run)
            require(reader["reader_binding"]==view["reader_binding"]==selection(run)[2], "Evidence changed. Retry the snapshot.")
            attach_navigation(reader, supplement)
            view.update(reader)
            from ..runtime.timing import timeline
            timing = timeline(run)
            view["timing"] = {k:timing[k] for k in ("wall_seconds", "recovery_intervals", "heartbeat_stale",
                "suspension_observed_seconds", "ready_wait_seconds", "configured_processes",
                "provider_backoff", "processes", "work_cost", "graph_rounds", "graph_adjudications",
                "graph_assemblies", "critical_dependency_chain", "author_flow", "handoffs") if k in timing}
            view.update(snapshot={"kind":"interim","authority":"no-new-verdict"},
                        title="Stage snapshot · "+view["title"], executor_alive=False,
                        control="snapshot",delivery_available=False,delivery_binding=None,run=run.name)
            (output/"snapshot.html").write_text(page(public_data(view)),encoding="utf-8")
            if "candidate_snapshot" in saved and "candidate.zip" in saved["candidate_snapshot"]["manifest"]["files"]:
                current = saved["candidate_snapshot"]
                require(view["pipeline"]["candidate"].get("zip_sha256")==current["manifest"]["files"]["candidate.zip"]["sha256"],
                        "The candidate changed while exporting.")
                snapshot_copy(verified_file(current,"candidate.zip"),output/"candidate.zip")
            if view.get("review_source"):
                from .review_source import archive, ARCHIVE
                (output/ARCHIVE).write_bytes(archive(run,view["reader_binding"]))
            require(selection(run)[2] == view["reader_binding"], "Evidence changed while exporting. Retry the snapshot.")
            write_json(output/"snapshot.json", {"kind":"interim","reader_binding":view["reader_binding"],
                       "request_sha256":view["request_sha256"], "files":tree_manifest(output)})
        else:
            require("delivery" in saved, "No committed delivery. Use snapshot for a clearly marked interim report.")
            delivery = saved["delivery"]
            root = Path(delivery["artifact"])
            verify_tree(root,delivery["manifest"])
            verify_bundle(root,digest(load_json(run/"request.json")))
            release = load_json(root/"release.json")
            require(release["display"] == "passed", "The original browser test is still pending.")
            verdict = release["verdict"]
            for name in PUBLIC:
                snapshot_copy(verified_file(delivery,name),output/name)
            require(tree_manifest(output)=={n:delivery["manifest"]["files"][n] for n in PUBLIC},
                    "The exported bytes differ from the immutable delivery.")
        require(not target.exists(), "Destination was created during export.")
        os.rename(output, target)
    # A frozen delivery can itself be interim, e.g. a synthetic test or
    # unresolved mathematical objections. Report the bound verdict explicitly.
    return {"path":str(target), "kind":"snapshot" if snapshot else "delivery",
            "interim":verdict == "interim", "verdict":verdict, "files":tree_manifest(target)}
