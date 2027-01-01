"""Read explicit Lean/source associations as an editable candidate, never a verdict.

Use the same lexical declaration table as author_index.expand, guarded by the
source auditor for nested comments, string literals and unfinished files.
Compilation, proof dependency checks and independent review remain mandatory.
"""
from collections import defaultdict
from functools import lru_cache
from hashlib import sha256
import importlib.util
from pathlib import Path
import re

from ..core.contracts import digest, require
from ..core.files import inside, tree_manifest
from ..core.lean_bindings import DECLARATION_NAME
from ..core.obligations import mandatory_goals
from ..core.policy import unique
from ..core.schemas import validate
from . import author_index
from .lean import TOOLS, source_display_tool
from .preflight import statement_context_template

FORMAT = "mpv-author-capture/1"
MARKER = re.compile(r"^[ \t]*--[ \t]*mpv:(.*)$")
PROOF = {"theorem", "lemma"}


def guide():
    return (
        "Write Lean first. Before IDs exist, use -- mpv:node @label:thm:main for a literal TeX label, "
        "or -- mpv:node @lines:paper.tex:31-35 for an exact statement span. These replace node IDs "
        "throughout. Use @lines:FILE:FIRST-LAST also for a unique local goal or the step within a node, "
        "e.g. -- mpv:step @label:thm:main @lines:paper.tex:39-40 Apply cancellation. "
        "For overlapping items append #START-END for the exact registered zero-based character span "
        "(exclusive end within the joined lines). A local goal can additionally use /KIND, e.g. "
        "@lines:paper.tex:42-42#0-12/statement_clause. Use a current ID when the exact anchor is ambiguous. "
        "Keep unique source anchors when IDs arrive. Resolve only unmatched or ambiguous ones. "
        "Put standalone -- mpv:node ID or -- mpv:goal ID immediately above a named top-level declaration "
        "(or use its suggested name). A theorem supplies its own proof by default. "
        "For separate statements use -- mpv:proof NODE_ID or -- mpv:certificate GOAL_ID above the theorem. "
        "Use -- mpv:witness NODE_ID above the construction. -- mpv:premise ID above a theorem "
        "explicitly assigns it to all mapped uses of that premise. -- mpv:step NODE_ID STEP_ID explanation "
        "above a theorem maps the whole proof, or inside its proof the next tactic line. Stack markers "
        "without blank lines. A def or abbrev can supply a construction. Keep it and place step markers on "
        "a theorem proving the actual property. Use the explicit index for ambiguous ranges or per-use evidence. "
        "Capture only makes candidates. Unresolved bindings, compiler checks and reviews still apply."
    )


def _source_anchors(nodes, goals):
    """Index the whole registry, even when dispatching only one subsection."""
    anchors = defaultdict(lambda: defaultdict(set))

    def add(group, row):
        span = row["source"]
        key = f"@lines:{span['file']}:{span['start_line']}-{span['end_line']}"
        keys = [key]
        if offsets := span.get("offsets"):
            keys.append(f"{key}#{offsets['start']}-{offsets['end']}")
        for anchor in keys:
            anchors[group][anchor].add(row["id"])
            if group == "goal":
                anchors[group][anchor + "/" + row["kind"]].add(row["id"])

    for node in nodes.values():
        add("node", node)
        label = node.get("tex_label")
        if label:
            # A display label or a label supplied by the worker alone is insufficient.
            source = node["source"]
            text = source_display_tool().tex_without_comments(source["excerpt"])
            if source["file"].endswith(".tex") and len(re.findall(
                    r"(?<!\\)\\label\s*\{\s*" + re.escape(label) + r"\s*\}", text)) == 1:
                anchors["node"]["@label:" + label].add(node["id"])
            else:
                anchors["node"]["@label:" + label].add(None)
        for step in node["proof_steps"]:
            add(("step", node["id"]), step)
    for goal in goals.values():
        add("goal", goal)
    return anchors


def _resolve(records, allowed, issue):
    """Resolve only explicit source anchors. Never infer dependencies or step explanations."""
    anchored = defaultdict(list)
    normalized = []
    anchors = None
    for file, line, note, row, start, end in records:
        parts = note.split(maxsplit=3)
        kind = parts[0] if parts else ""
        if kind in allowed and kind != "premise" and len(parts) == (4 if kind == "step" else 2):
            for i in range(1, 3 if kind == "step" else 2):
                token = parts[i]
                if not token.startswith(("@lines:", "@label:")):
                    continue
                group = "goal" if kind in {"goal", "certificate"} else "node"
                ids = allowed[kind]
                if i == 2:
                    if parts[1] not in ids:
                        issue("marker", note, "unknown_or_malformed", file=file, line=line)
                        break
                    group = ("step", parts[1])
                    ids = {s["id"] for s in ids[parts[1]]["proof_steps"]}
                if anchors is None:
                    anchors = _source_anchors(allowed["node"], allowed["goal"])
                matches = anchors[group].get(token, set())
                if len(matches) != 1 or None in matches or token in ids and token not in matches:
                    issue("marker", note, "ambiguous_or_unbound_source", file=file, line=line,
                          anchor=token, candidates=sorted(m for m in matches if m is not None))
                    if row and kind in {"node", "goal"}:
                        anchored[(file, row["start_line"], kind)].append(None)
                    break
                parts[i] = next(iter(matches))
            else:
                if row and kind in {"node", "goal"}:
                    anchored[(file, row["start_line"], kind)].append(parts[1])
                normalized.append((file, line, note, row, start, end, parts))
            continue
        normalized.append((file, line, note, row, start, end, parts))
    return normalized, anchored


def suggested_name(kind, identifier):
    """A reserved, portable Lean name, stable under reordering and punctuation."""
    require(kind in {"node", "goal"} and isinstance(identifier, str) and identifier,
            "Choose a source node or local goal ID.")
    return "mpv_" + kind + "_" + digest([FORMAT, kind, identifier])[:20]


@lru_cache(maxsize=1)
def _scanner():
    spec = importlib.util.spec_from_file_location("mpv_capture_lexer", TOOLS / "lean_source_audit.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    # A line beginning inside one of these regions is never a marker or
    # declaration, even if it has the requested spelling (e.g. a raw string).
    def record_region(method):
        def tracked(self, *args, **kwargs):
            start = self.position
            result = method(self, *args, **kwargs)
            if self.position > start:
                a, b = self.location(start)["line"], self.location(self.position - 1)["line"]
                self.inactive.update(range(a + 1, b + 1))
            return result
        return tracked

    class Scanner(module._Lexer):
        block_comment = record_region(module._Lexer.block_comment)
        raw_string = record_region(module._Lexer.raw_string)
        quoted_identifier = record_region(module._Lexer.quoted_identifier)
        string = record_region(module._Lexer.string)

    return Scanner


@lru_cache(maxsize=128)
def _scan(text):
    """Parse each distinct source once, including across successive snapshots."""
    scan = _scanner()(text, "")
    scan.inactive = set()
    try:
        scan.code()
    except RecursionError:
        return {}, {}, {}, "excessive_lexical_nesting"
    if scan.errors:
        return {}, {}, {}, "incomplete_lexical_region"
    lines = text.splitlines()
    markers = {n: match[1].strip() for n, raw in enumerate(lines, 1)
               if n not in scan.inactive and (match := MARKER.fullmatch(raw))}
    names = author_index._declarations(text)
    forbidden = {item["line"] for item in scan.findings}
    starts, bodies = {}, {}
    for decls in names.values():
        for decl in decls:
            start, end = decl["start_line"], decl["end_line"]
            if (start in scan.inactive or decl["placeholders"] or forbidden.intersection(range(start, end + 1))
                    or not DECLARATION_NAME.fullmatch(decl["declaration"]) or
                    re.match(r"^(?:@\[.*?\]\s*)?(?:(?:protected|public|noncomputable)\s+)*(?:private|unsafe|partial|meta|local)\b",
                             decl["code"])):
                continue
            if decl["kind"] in PROOF:
                body = source_display_tool().lean_mask(decl["proof"]).removeprefix(":=").strip()
                if not body or body == "by" or re.fullmatch(r"(?:by\s+(?:exact\s+)?)?\??_", body):
                    continue
                first = start + decl["statement"].count("\n") + 1
                for n in range(first, end + 1):
                    if n not in scan.inactive and lines[n - 1].startswith((" ", "\t")) and n not in markers:
                        bodies[n] = decl
            starts[start] = decl
    found = {}
    target = 0
    for n, note in markers.items():
        if n >= target:
            target = n + 1
            while target in markers:
                target += 1
        if target in starts:
            decl = starts[target]
            found[n] = (note, decl, target, decl["end_line"])
        elif (target in bodies and note.startswith("step ") and
              source_display_tool().lean_mask(lines[target - 1]).strip()):
            found[n] = (note, bodies[target], target, target)
        else:
            found[n] = (note, None, None, None)
    return names, starts, found, None


def _project(project, reserved, issue):
    manifest = tree_manifest(project)
    names = defaultdict(int)
    proposed = defaultdict(list)
    records = []
    for file, binding in manifest.items():
        path = Path(file)
        if path.suffix != ".lean" or path.name == "lakefile.lean" or any(p.startswith(".") for p in path.parts):
            continue
        raw = inside(project, file).read_bytes()
        require(sha256(raw).hexdigest() == binding["sha256"], "Lean file changed during capture: " + file)
        text = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        decls, starts, markers, error = _scan(text)
        if error:
            issue("file", file, error)
            # Still count names which would make author_index.expand ambiguous.
            decls = author_index._declarations(text)
        for name, matches in decls.items():
            names[name] += len(matches)
        for row in starts.values():
            key = reserved.get(row["declaration"].rsplit(".", 1)[-1])
            if key:
                proposed[key].append((row, file))
        for line, (note, row, start, end) in markers.items():
            records.append((file, line, note, row, start, end))
    require(manifest == tree_manifest(project), "Lean workspace changed during capture.")
    return names, proposed, records, digest(manifest)


def capture(work: Path, inventory: dict, *, targets=None) -> dict:
    """Extract the valid part of a snapshot. Missing or ambiguous bindings stay open."""
    all_nodes = unique(inventory["nodes"])
    scope = set(all_nodes if targets is None else targets)
    require(scope <= all_nodes.keys(), "Unassigned target in automatic Lean capture.")
    nodes = {k: v for k, v in all_nodes.items() if k in scope}
    all_goals = mandatory_goals(inventory)
    goals = {k: v for k, v in all_goals.items() if v["node"] in scope}
    steps = {(k, step["id"]) for k, v in nodes.items() if v["scope_role"] == "target"
             for step in v["proof_steps"]}
    premises = unique(inventory["premises"])
    reserved = {suggested_name(kind, key): (kind, key)
                for kind, ids in (("node", all_nodes), ("goal", all_goals)) for key in ids}
    require(len(reserved) == len(all_nodes) + len(all_goals), "Automatic Lean name collision.")
    suggested = {"nodes": {}, "goals": {}}
    for name, (kind, key) in reserved.items():
        if key in (nodes if kind == "node" else goals):
            suggested[kind + "s"][key] = name
    unresolved, index = [], author_index.starter()

    def issue(kind, key, reason, **details):
        unresolved.append({"kind": kind, "id": key, "reason": reason, **details})

    require(not (work / "project").is_symlink(), "Use the real project root for source capture.")
    names, proposed, records, project_sha = _project(inside(work, "project"), reserved, issue)
    allowed = {"node": all_nodes, "goal": all_goals, "proof": all_nodes, "certificate": all_goals,
               "step": all_nodes, "witness": all_nodes, "premise": premises}
    selected, marked = _match(names, proposed, records, allowed, nodes, goals, steps, issue)
    _bind(index, selected, marked, nodes, goals, steps, issue)
    _premises(index, selected, inventory, premises, targets, issue)
    validate(index, author_index.schema())
    return {"schema": FORMAT, "index": index, "unresolved": unresolved, "suggested": suggested,
            "inventory_sha256": digest(inventory), "project_sha256": project_sha,
            "index_sha256": digest(index), "advisory_only": True, "acceptance_inherited": False}


def _match(names, proposed, records, allowed, nodes, goals, steps, issue):
    candidates = defaultdict(list)
    records, anchored = _resolve(records, allowed, issue)
    for file, line, note, row, start, end, parts in records:
        kind = parts[0] if parts else ""
        key = parts[1] if len(parts) >= 2 else ""
        where = {"file": file, "line": line}
        if kind not in allowed or key not in allowed[kind] or len(parts) != (4 if kind == "step" else 2):
            issue("marker", note, "unknown_or_malformed", **where)
            continue
        if (kind in {"node", "proof", "witness", "step"} and key not in nodes
                or kind in {"goal", "certificate"} and key not in goals):
            continue
        if kind == "step" and (key, parts[2]) not in steps:
            issue(kind, key, "unassigned_step", step=parts[2], **where)
            continue
        token = (kind, key, parts[2]) if kind == "step" else (kind, key)
        candidates[token].append((row, where, start, end, parts[-1]))
    for token, rows in proposed.items():
        for row, file in rows:
            anchored[(file, row["start_line"], token[0])].append(token[1])
            if token[1] not in (nodes if token[0] == "node" else goals):
                continue
            if not any(item[0] == row and item[1]["file"] == file for item in candidates[token]):
                candidates[token].append((row, {"file": file, "line": row["start_line"]}, None, None, None))

    selected = {}
    for token, rows in candidates.items():
        kind, key = token[:2]
        if len(rows) != 1:
            issue(kind, key, "ambiguous_marker", locations=[r[1] for r in rows])
            continue
        row, where, start, end, explanation = rows[0]
        if not row or names[row["declaration"]] != 1:
            issue(kind, key, "ineligible_or_ambiguous_declaration", **where)
            continue
        owners = anchored.get((where["file"], row["start_line"], kind), ())
        if None in owners or len(set(owners)) > 1:
            issue(kind, key, "conflicting_source_annotations", **where)
            continue
        theorem = row["kind"] in PROOF
        if ((kind in {"proof", "certificate", "step", "premise"} and not theorem)
                or (kind == "witness" or kind == "node" and nodes[key]["kind"] == "definition") and theorem):
            issue(kind, key, "wrong_declaration_kind", **where)
            continue
        if kind == "step":
            selected[token] = {"node": key, "step": token[2], "file": where["file"], "start_line": start,
                               "end_line": end, "declarations": [row["declaration"]], "explanation": explanation}
        else:
            selected[token] = row

    return selected, set(candidates)


def _bind(index, selected, marked, nodes, goals, steps, issue):
    proved = set()
    for kind, items, secondary in (("node", nodes, "proof"), ("goal", goals, "certificate")):
        for key, item in items.items():
            if kind == "goal" and item["node"] not in index["nodes"]:
                continue
            row = selected.get((kind, key))
            if not row:
                if (kind, key) not in marked:
                    issue(kind, key, "missing_declaration")
                continue
            proof = selected.get((secondary, key))
            name = row["declaration"]
            if row["kind"] in PROOF and (secondary, key) not in marked:
                proof = row
            if kind == "node" and item["kind"] == "definition" and ("proof", key) in marked:
                issue(kind, key, "definition_cannot_have_proof")
                continue
            selection = {"goal" if kind == "goal" else "statement": name}
            if proof:
                selection["proof"] = proof["declaration"]
                if kind == "node":
                    proved.add(key)
            elif kind == "goal" or item["kind"] != "definition":
                issue(secondary, key, "missing_proof")
            if kind == "node":
                witness = selected.get(("witness", key))
                if witness:
                    selection["construction"] = witness["declaration"]
                elif item["kind"] == "construction":
                    issue("witness", key, "missing_construction")
            index[kind + "s"][key] = author_index.selection(selection, goal=kind == "goal")
    for nid, sid in sorted(steps):
        row = selected.get(("step", nid, sid))
        if row and nid in proved:
            index["steps"].append(row)
        else:
            issue("step", nid, "missing_step_or_proof", step=sid)


def _premises(index, selected, inventory, premises, targets, issue):
    uses = defaultdict(list)
    for ctx in statement_context_template(inventory, set(index["nodes"])):
        for premise in ctx["premises"]:
            if premise["mode"] == "open":
                uses[premise["id"]].append(ctx["id"])
    for pid, assigned in uses.items():
        cert = selected.get(("premise", pid))
        if cert:
            index["premises"].append({"premise": pid, "proposition": cert["declaration"],
                                      "proof": cert["declaration"], "goals": assigned})
        else:
            issue("premise", pid, "missing_certificate", goals=assigned)
    for kind, key, *_ in selected:
        if kind == "premise" and key not in uses and (targets is None or premises[key]["kind"] == "hypothesis"):
            issue(kind, key, "no_assignable_uses")
