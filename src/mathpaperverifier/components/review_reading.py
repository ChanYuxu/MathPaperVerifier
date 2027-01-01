"""Small, exact reading indexes for large independent review packets."""
from ..core.contracts import canonical, digest, require, write_json
from ..core.files import inside, file_sha256


INDEX = "review-reading/index.json"


def reading_index(work, packet):
    from .history_reading import FILE, reading
    files = {}
    if book := reading(packet):
        write_json(work / FILE, book)
        files[FILE] = file_sha256(work / FILE)
    if len(canonical(packet)) < 64 * 1024:
        return files

    def publish(value):
        name = "review-reading/" + digest(value) + ".json"
        if name not in files:
            path = work / name
            write_json(path, value)
            files[name] = file_sha256(path)
        return name

    index = {key: value for key, value in packet.items() if key not in {"units", "shared_evidence"}}
    index["units"] = {}
    for key, unit in packet["units"].items():
        index["units"][key] = {"nodes": unit["nodes"], "rows": unit["rows"], "evidence_file": publish(unit["evidence"])}
    index["shared_evidence"] = {key: publish(value) for key, value in packet["shared_evidence"].items()}
    write_json(work / INDEX, index)
    files[INDEX] = file_sha256(work / INDEX)
    return files


def check_reading_index(work, files):
    for name, sha in files.items():
        require(file_sha256(inside(work, name)) == sha, "The independent review reading material changed: " + name)


def index_previous_work(work, request):
    rows = request.get("previous_attempts", [])
    previous = request.get("changes_since_draft", {}).get("history_count", 0)
    small = len(canonical(rows)) <= 8 * 1024
    if small and not previous:
        return
    # Keep the latest actual request for this author/reviewer inline. All
    # other findings stay accessible by event, job and exact file.
    current = request["task"]["id"]
    latest = next((idx for idx in range(len(rows) - 1, -1, -1)
                   if rows[idx].get("target") == current or (rows[idx].get("review") or {}).get("task") == current), None)
    compact = []
    for idx, row in enumerate(rows):
        if idx >= previous and (small or idx == latest):
            compact.append(row)
            continue
        name = "review-history/" + digest(row) + ".json"
        write_json(work / name, row)
        compact.append({"event": row.get("event"), "target": row.get("target"),
                       "review_task": (row.get("review") or {}).get("task"), "record_file": name})
    request["previous_attempts"] = compact
    request["instructions"] += ("\nPrevious changes are indexed by event and job. Open the listed record files for "
                                "relevant prior findings, including earlier adverse judgments and their exact sources.")
