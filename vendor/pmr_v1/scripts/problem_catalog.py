"""Derived, read-only problem navigation across attached research workspaces.

Identity comes from problem keys, exact target text and frozen task handoffs.
Shared citations, titles and directory proximity never establish a connection.
Navigation does not transfer a proof verdict between stages or source versions.
"""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
from pathlib import PurePosixPath
import re

ROLES = ("collector", "prover", "verifier", "writer")


def text(value):
    return value.strip() if isinstance(value, str) else ""


def normalized(value):
    return " ".join(text(value).split())


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()[:20]


def question(problem):
    value = problem.get("question", {})
    return value if isinstance(value, dict) else {}


def identity(problem):
    return ("canonical:" + text(problem["canonical_key"]) if text(problem.get("canonical_key")) else
            "id:" + text(problem["id"]) + ":" + digest(normalized(question(problem).get("statement"))))


def problem_tokens(problem):
    tokens = set()
    for field in ("canonical_key", "id"):
        if text(problem.get(field)):
            tokens.add((field, text(problem[field])))
    statement = normalized(question(problem).get("statement"))
    if statement:
        tokens.add(("target", statement))
    return tokens


def is_problem(value):
    return isinstance(value, dict) and isinstance(value.get("question"), dict) and bool(
        text(value.get("id")) or text(value.get("canonical_key")))


def stage_record(data, linked=True):
    run, specific = data["run"], data["role_data"]
    role, activity = run["role"], run.get("activity", {}) if linked else {}
    candidate = specific.get("candidate", {})
    count = 0
    if role == "collector":
        label = "已保存来源与问题"
    elif role == "prover":
        count = len(candidate.get("claims", [])) if isinstance(candidate.get("claims"), list) else 0
        label = ("内部挑战已通过" if specific.get("current_is_exported") and
                 data.get("assessment", {}).get("internal_challenge") == "passed" else
                 "完整书面证明候选" if candidate.get("complete") else "已有证明研究" if count else "尚待展开证明")
    elif role == "verifier":
        nodes = specific.get("report", {}).get("nodes", [])
        count = len(nodes) if isinstance(nodes, list) else 0
        label = "核验报告已交付" if specific.get("current_is_exported") else "已有核验记录" if count else "尚待核验"
    else:
        count = sum(name.endswith(".pdf") for name in specific.get("delivered", {}))
        label = "论文交付已保存" if specific.get("current_is_exported") else "已有写作记录"
    return {"run": run["key"], "title": run.get("display_title", run["title"]), "label": label,
            "updated_at": run["updated_at"], "activity": activity, "items": count,
            "exported": bool(specific.get("current_is_exported")),
            "human_review": run.get("human_review", "pending"), "target_linked": linked}


def handoff_document(data, file, path, read_bound):
    raw = read_bound(data, file)
    if path.suffix == ".json":
        value = json.loads(raw)
        if isinstance(value, dict):
            value = value.get("problem", value)
            if isinstance(value, dict):
                if is_problem(value) or isinstance(value.get("target_statement"), str):
                    return value, ("task-hash", file["sha256"])
                if path.parts[0] == "input":
                    return value, None
    elif path.suffix == ".tex" and path.name == "main.tex":
        body = raw.decode("utf-8")
        if r"\begin{document}" in body and re.search(r"\\begin\{(?:theorem|lemma|proposition)\}", body):
            return None, ("manuscript-hash", file["sha256"])
    elif path.parts[0] == "input" and data["run"]["role"] == "prover":
        return None, ("target", normalized(raw.decode("utf-8")))
    return None, None


def task_relations(data, read_document):
    """Extract the exact target tokens and handoffs of one saved run."""
    # Reviews and literature lists cannot connect runs by citation or title.
    docs, tokens, refs = [], set(), set()
    specific = data["role_data"]
    docs.extend(v for name in ("candidate", "report", "delivery")
                if isinstance((v := specific.get(name)), dict))
    for file in data.get("files", []):
        path = PurePosixPath(file["path"])
        if not file.get("sha256") or file.get("group") in {"working", "command", "live"}:
            continue
        if any(part in {"sources", "references", "source-excerpts", "lean-project", "baseline"} for part in path.parts):
            continue
        if (data["run"]["role"] == "collector" and path.parts[0] != "input" and
                (len(path.parts) < 2 or path.parts[1] != specific.get("current_artifact"))):
            continue  # Older questions in one collection are not its live target.
        if path.suffix not in {".json", ".tex", ".txt", ".md"} or file.get("bytes", 0) > 2_000_000:
            continue
        try:
            doc, token = read_document(file, path)
            if doc is not None:
                docs.append(doc)
            if token is not None:
                tokens.add(token)
        except (OSError, ValueError, UnicodeError, KeyError):
            continue
    for doc in docs:
        if is_problem(doc):
            tokens.update(problem_tokens(doc))
        if text(doc.get("problem_id")):
            tokens.add(("id", text(doc["problem_id"])))
        if text(doc.get("target_statement")):
            tokens.add(("target", normalized(doc["target_statement"])))
        provenance = doc.get("provenance", {})
        verification = doc.get("verification", {})
        for obj in (doc, provenance if isinstance(provenance, dict) else {},
                    verification if isinstance(verification, dict) else {}):
            refs.update(text(obj[name]) for name in ("collector_run", "prover_run", "verifier_run", "writer_run", "export")
                        if text(obj.get(name)))
    return tokens, refs


def build_catalog(details, library, read_bound, *, relations=None):
    """read_bound accepts a detail and its manifest-bound file; returns bytes."""
    details = [d for d in details if not d["run"].get("synthetic")]
    entries, token_index, records = {}, defaultdict(set), {}

    def add_problem(problem, workspace="", saved=False):
        if not is_problem(problem):
            return None
        key = "problem-" + digest(identity(problem))
        if key not in entries or (saved and not entries[key]["saved"]):
            old = entries.get(key, {})
            entries[key] = {"key": key, "id": text(problem.get("id")),
                            "title": text(problem.get("title")) or "研究问题",
                            "summary": text(question(problem).get("summary")) or text(question(problem).get("statement")),
                            "category": text(problem.get("category_id")) or "未分类",
                            "problem": problem, "saved": saved, "record": "library" if saved else "candidate",
                            "workspaces": set(old.get("workspaces", set())),
                            "stages": {role: [] for role in ROLES}}
        if workspace:
            entries[key]["workspaces"].add(workspace)
        for token in problem_tokens(problem):
            token_index[token].add(key)
        return key

    for row in library:
        add_problem(row["problem"], row["workspace"], True)
    for data in details:
        if data["run"]["role"] == "collector":
            candidate = data["role_data"].get("candidate", {})
            add_problem(candidate.get("problem", candidate), data["workspace"])

    for data in details:
        key = data["run"]["key"]
        tokens, refs = relations(data) if relations else task_relations(
            data, lambda file, path: handoff_document(data, file, path, read_bound))
        seeds = set().union(*(token_index[t] for t in tokens if len(token_index.get(t, ())) == 1))
        records[key] = {"data": data, "tokens": tokens, "seeds": seeds, "refs": refs}

    # Only components with one unambiguous problem identity propagate handoffs.
    # Conflicting explicit targets never get merged by a shared manuscript.
    neighbors, holders = defaultdict(set), defaultdict(set)
    for key, record in records.items():
        for token in record["tokens"]:
            holders[token].add(key)
        for ref in record["refs"]:
            for other, item in records.items():
                path = item["data"]["run_path"]
                if ref == item["data"]["run"]["id"] or ref == path or ref.startswith(path + "/"):
                    neighbors[key].add(other)
                    neighbors[other].add(key)
    for group in holders.values():
        for key in group:
            neighbors[key].update(group - {key})
    assigned, visited, ambiguous = {}, set(), []
    for first in records:
        if first in visited:
            continue
        stack, group = [first], set()
        while stack:
            key = stack.pop()
            if key in group:
                continue
            group.add(key)
            stack.extend(neighbors[key] - group)
        visited.update(group)
        seeds = set().union(*(records[k]["seeds"] for k in group))
        for key in group:
            direct = records[key]["seeds"]
            if len(seeds) == 1:
                assigned[key] = next(iter(seeds))
            elif len(direct) == 1:
                assigned[key] = next(iter(direct))
            else:
                if len(seeds) > 1:
                    ambiguous.append(key)
                data = records[key]["data"]
                if data["run"]["role"] == "collector":
                    continue  # A collection scope is a task, not another question.
                target = next((value for kind, value in records[key]["tokens"] if kind == "target"), "")
                topic = "research-" + digest(key)
                entries[topic] = {"key": topic, "id": "", "title": data["run"].get("display_title", data["run"]["title"]),
                                  "summary": target, "category": "未分类", "problem": {"question": {"statement": target}},
                                  "saved": False, "record": "research", "workspaces": set(),
                                  "stages": {role: [] for role in ROLES}}
                assigned[key] = topic

    for key, topic in assigned.items():
        data = records[key]["data"]
        entries[topic]["stages"][data["run"]["role"]].append(stage_record(data))
    for entry in entries.values():
        # A Collector catalogue can contain many problems from one collection.
        # Its current activity belongs only to the exact current target.
        if entry["saved"] and not entry["stages"]["collector"]:
            for key, record in records.items():
                data = record["data"]
                if data["run"]["role"] == "collector" and data["workspace"] in entry["workspaces"]:
                    entry["stages"]["collector"].append(stage_record(data, linked=False))
        entry.pop("workspaces")
        for stages in entry["stages"].values():
            stages.sort(key=lambda s: (bool(s["activity"].get("executing")), s["updated_at"], s["run"]), reverse=True)
        entry["active"] = any(s["activity"].get("executing") for stages in entry["stages"].values() for s in stages)
        entry["updated_at"] = max((s["updated_at"] for stages in entry["stages"].values() for s in stages), default="")
    problems = sorted(entries.values(), key=lambda p: (p["active"], p["updated_at"], p["key"]), reverse=True)
    return {"problems": problems, "run_problems": {key: [topic] for key, topic in assigned.items()},
            "summary": {"total": len(problems), "saved": sum(p["saved"] for p in problems),
                        "active": sum(p["active"] for p in problems),
                        "stages": {role: sum(bool(p["stages"][role]) for p in problems) for role in ROLES}},
            "ambiguous_runs": sorted(ambiguous), "derived_navigation_only": True}
