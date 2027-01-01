"""A private, untrusted source suggestion for a stopped paper author.

No imports, builds, credentials, responses or reviews cross this boundary.
The original author opts in by selecting the text and submitting a fresh index.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core.contracts import digest, load_json, require, write_json, digest_without
from ..core.files import inside, tree_manifest, read_json_at
from ..core.schemas import validate
from ..core.store import Store
from ..runtime.usage import codex_observation
from . import author_index

EVENT = "interrupted_statement_saved"


def proposal(store, row):
    """Extract only human-readable math from the same interrupted assignment."""
    require(row["state"] == "interrupted" and row["ended"] and not row["artifact"],
            "Expected an interrupted, uncommitted writer.")
    root = inside(store.run, "work/" + row["id"])
    def read(name):
        return read_json_at(root, name + ".json")
    controller, continuation = read("controller-context"), read("author-continuation")
    task = controller["task"]
    sid = continuation["session_id"]
    require(sid and task["role"] == "statements" and task["id"] == row["job"]
            and task["options"].get("paper_batch") and task["component"] == "codex.exec"
            and controller["context"]["request_sha256"] == digest(load_json(store.run / "request.json")),
            "Not a native paper author on this request.")
    receipt = read("execution/receipt")
    require(receipt["interrupted"] and not receipt["timeout"] and receipt["ended"]
            and Path(receipt["cwd"]).is_absolute() and Path(receipt["cwd"]).resolve(strict=True) == root
            and not (root/"response.json").is_symlink()
            and not ((root/"response.json").exists() and (root/"response.json").stat().st_size),
            "Only stopped writers without a response are eligible.")
    meta = json.loads(row["result_meta"])
    observed = read("usage-observation")
    log = codex_observation(inside(root, "execution/stdout.jsonl"))
    require(not meta["synthetic"] and not observed["synthetic"]
            and not any(o["completed"] for o in (meta, observed, log))
            and meta["session_id"] == observed["session_id"] == sid
            and meta["sessions"] == observed["sessions"] == log["sessions"] == [sid],
            "Interrupted author identity mismatch.")
    plan, base, index = read("evidence-plan"), read("candidate-template"), read("candidate")
    require(plan["basis_sha256"] == digest_without(plan, "basis_sha256")
            and not plan["basis"]["provisional"] and plan["basis"]["template"] == digest(base)
            and controller["inputs"]["inventory"]["manifest_sha256"] == plan["basis"]["inventory"]
            and "return_response" not in index, "Stale or non-mathematical draft index.")
    validate(index, author_index.schema(base))
    project = inside(root, "project")
    files = {k:v for k,v in tree_manifest(project).items()
             if k.endswith(".lean") and k != "lakefile.lean" and not k.startswith("source/")}
    require(files and sum(v["bytes"] for v in files.values()) <= 16*1024*1024
            and all(all(s.isidentifier() for s in Path(name).with_suffix("").parts) for name in files),
            "Expected ordinary Lean module text.")
    sources = {k:inside(project,k).read_bytes().decode() for k in files}
    require(all(tree_manifest_entry(sources[k]) == v for k,v in files.items())
            and read("candidate") == index, "Interrupted draft changed during capture.")
    return {"attempt":row["id"], "job":row["job"], "controller_sha256":digest(controller),
            "continuation_sha256":digest([sid,continuation["previous_attempt"]]),
            "plan_sha256":plan["basis_sha256"], "receipt_sha256":digest(receipt),
            "sources":sources, "index":index, "advisory_only":True,"acceptance_inherited":False}


def tree_manifest_entry(text):
    from hashlib import sha256
    raw = text.encode()
    return {"bytes":len(raw), "sha256":sha256(raw).hexdigest()}


def offer(context, task, plan, request):
    if (task.role != "statements" or task.component != "codex.exec"
            or not task.options.get("paper_batch") or not context.config.get("author_continuation")):
        return
    store = Store(context.run)
    if not store.path.is_file():
        return
    try:
        with store.transaction(write=False) as db:
            row = db.execute("""SELECT p.* FROM attempts c JOIN attempts p ON p.job=c.job AND p.started<c.started
                WHERE c.id=? AND c.job=? AND c.state='running' ORDER BY p.started DESC LIMIT 1""",
                (context.attempt, task.id)).fetchone()
        if not row or row["state"] != "interrupted":
            return
        records = [e["payload"] for e in store.events(kind=EVENT) if e["payload"]["attempt"] == row["id"]]
        if records:
            item = read_json_at(context.run, "interrupted-writers/" + row["id"] + ".json")
            require(len(records)==1 and digest(item)==records[0]["sha256"], "Changed private writer proposal.")
        else:
            item = proposal(store,row)
        work = context.work
        prior = context.config.get("author_continuation") or {}
        require(item["controller_sha256"] == digest(load_json(work / "controller-context.json"))
                and item["plan_sha256"] == plan["basis_sha256"]
                and item["continuation_sha256"] == digest([prior.get("session_id"), prior.get("previous_attempt")])
                and item["attempt"] == row["id"] and item["job"] == task.id and item["advisory_only"]
                and item["acceptance_inherited"] is False, "Assignment, author or evidence changed.")
        diff = []
        with TemporaryDirectory(dir=work) as tmp:
            directory = Path(tmp) / "interrupted-statement"
            directory.mkdir()
            write_json(directory/"index.json",item["index"])
            for name,text in item["sources"].items():
                target = inside(directory, name + ".txt", exists=False)
                original = inside(work/"project",name,exists=False)
                if original.is_file() and original.read_bytes() == text.encode():
                    continue
                diff.append(name)
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_text(text, encoding="utf-8")
            directory.rename(work/"interrupted-statement")
        event = {"attempt":row["id"],"sha256":digest(item),"different_modules":sorted(diff),
                 "advisory_only":True,"acceptance_inherited":False}
        context.emit("interrupted_statement_offered",event)
        request["interrupted_statement"] = event
        request["instructions"] += (
            "\nYour last statement turn stopped before submission. First inspect interrupted-statement/index.json "
            "and the changed <module>.lean.txt files listed in interrupted_statement. These are untrusted suggestions "
            "from your own interrupted turn. The foundation, build and checklist remain authoritative. Reapply the "
            "useful Lean edits in project/ and recompile them. To continue your selections after checking them use "
            "b=Finish() then b.index=b._read('interrupted-statement/index.json') and print(b.remaining()). "
            "Check every changed binding and submit a fresh complete candidate. No prior approval was imported.")
    except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError) as exc:
        context.emit("interrupted_statement_unavailable",{"reason":str(exc)[:220]})
