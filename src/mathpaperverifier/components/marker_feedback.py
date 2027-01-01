"""Cheap structural hints for newly built source files. Never a proof acknowledgment."""
from collections import defaultdict
from .author_capture import _scan, PROOF
from ..core.contracts import load_json
from ..core.files import inside, read_json_at


def misplaced(text):
    if "mpv:" not in text:
        return {}
    _, _, markers, failure = _scan(text)
    if failure:
        return {}
    lines=defaultdict(list)
    for line, (note, decl, _, _) in markers.items():
        role = note.split(maxsplit=1)[0] if note else ""
        if not decl:
            if role in {"proof","witness","step","premise","certificate","goal","node"}:
                lines["unattached"].append(line)
        elif role in {"step","proof","premise","certificate"} and decl["kind"] not in PROOF:
            lines["proof_marker_on_definition"].append(line)
        elif role=="witness" and decl["kind"] in PROOF:
            lines["witness_on_proof"].append(line)
    return dict(lines)


def inspect(work, project, relative, reports):
    """One read per new compiler target. No workspace walks and no repeated cached imports."""
    targets = {relative}
    for item in reports:
        if item.get("reused"):
            continue
        try:
            receipt = read_json_at(work, item["path"])
            argv = receipt.get("argv",[])
            if (receipt.get("exit_code")==0 and isinstance(argv,list) and argv
                    and isinstance(argv[-1],str) and argv[-1].endswith(".lean")):
                targets.add(argv[-1])
        except (ValueError, KeyError, TypeError, OSError, RuntimeError):
            continue
    by_file={}
    for name in sorted(targets):
        try:
            path = inside(project,name)
            if not path.is_file() or path.suffix!=".lean" or path.stat().st_size > 2_097_152:
                continue
            if notes := misplaced(path.read_text(encoding="utf-8")):
                by_file[name]=notes
        except (OSError,ValueError,RuntimeError):
            continue
    if not by_file:
        return {}
    return {"advisory_only":True, "by_file":by_file,
            "hint":"A definition can give a construction. Bind its witness separately. "
                   "A step, premise, proof or certificate needs a named theorem proving the actual claim. "
                   "Recheck marker placement. Never change a statement to fit a marker."}
