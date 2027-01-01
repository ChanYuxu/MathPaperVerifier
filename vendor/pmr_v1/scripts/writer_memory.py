"""Writer's local author-edit evidence, conditional preferences and recall."""
from difflib import SequenceMatcher
from hashlib import sha256
import json
from pathlib import Path
import re

from source_display import tex_without_comments


SCHEMA = "pmr-writer-memory/1"
DEFAULT_PROFILE = Path(__file__).resolve().parents[1] / "projects/writer/workspace/author-memory/profile.json"
SNAPSHOT = "work/author-memory.json"
PAPERS_PER_REVIEW = 3
STAGES = ("abstract", "introduction", "section-title", "section-opening", "preliminaries",
          "proof", "references", "conclusion", "body")
HEADINGS = re.compile(r"\\(?:section|subsection)\*?\s*(?:\[[^\n]*?\]\s*)?\{")
PROOFS = re.compile(r"\\begin\{(proof\*?|pf)\}.*?\\end\{\1\}", re.S)
ABSTRACT = re.compile(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", re.S)
REFERENCES = re.compile(r"\\begin\{thebibliography\}.*?\\end\{thebibliography\}", re.S)
STATEMENT = re.compile(r"\\begin\{(theorem|lemma|proposition|corollary|definition|remark|example)\*?\}.*?\\end\{\1\*?\}", re.S)
LABEL = re.compile(r"\\label\{([^{}]+)\}")
PROTECTED = re.compile(
    r"(?<!\\)\$\$.*?(?<!\\)\$\$|(?<![\\$])\$(?!\$).*?(?<!\\)\$(?!\$)"
    r"|\\\(.*?\\\)|\\\[.*?\\\]"
    r"|\\begin\{((?:equation|align|alignat|flalign|eqnarray|gather|multline)\*?|displaymath)\}.*?\\end\{\1\}"
    r"|\\(?:cite\w*|(?:eq|auto|page)?ref)\*?(?:\[[^\]]*\])*\{[^{}]*\}",
    re.S,
)
FILLER = re.compile(r"\b(?:it is (?:easy|clear|obvious) to see(?: that)?|clearly|obviously|straightforwardly)\b", re.I)
GENERIC_TITLE = re.compile(r"^(?:main results?|proofs?|technical results?|related work)$", re.I)
RESULT_VERB = re.compile(r"\bwe\s+(?:prove|show|establish|construct|characterize|give a (?:new )?proof)\b", re.I)
RESEARCH_CONTEXT = re.compile(r"\b(?:open (?:problem|question)|long-standing question) in [a-z][a-z -]{2,48}(?=[,.;:]| of | posed | raised )", re.I)
RESULT_DESCRIPTION = re.compile(r"\bthe (?:main )?(?:theorem|result) (?:shows|states|asserts) that\b", re.I)
STOP_WORDS = set("a an and are as at be by for from in is it of on or that the this to we which with".split())


def digest(value):
    return sha256(value).hexdigest()


def key_of(prefix, *values):
    packed = json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return prefix + "-" + digest(packed)[:20]


def compact(text):
    return " ".join(text.split())


def words(text):
    return {w for w in re.findall(r"[^\W\d_]{2,}", text.lower()) if w not in STOP_WORDS}


def load_profile(path=DEFAULT_PROFILE):
    path = Path(path)
    if not path.exists():
        value = {"schema_version": SCHEMA, "revision": 0, "edits": {}, "preferences": {}, "uses": {}}
    else:
        value = json.loads(path.read_text())
    if (not isinstance(value, dict) or value.get("schema_version") != SCHEMA
            or not isinstance(value.get("revision"), int)
            or any(not isinstance(value.get(name), dict) for name in ("edits", "preferences", "uses"))):
        raise ValueError("Unsupported Writer author-memory profile.")
    maintenance = value.setdefault("maintenance", {"completed_papers": {}, "batches": []})
    if (not isinstance(maintenance, dict) or not isinstance(maintenance.get("completed_papers"), dict)
            or not isinstance(maintenance.get("batches"), list)):
        raise ValueError("Invalid Writer memory maintenance record.")
    return value


def save_profile(path, profile):
    from research import save

    profile["revision"] += 1
    save(path, profile)


def freeze(run_stage, profile_path):
    from research import save

    profile_path = Path(profile_path).expanduser().resolve()
    profile = load_profile(profile_path)
    snapshot = {
        "schema_version": SCHEMA, "revision": profile["revision"],
        "preferences": [row for row in profile["preferences"].values() if row["status"] != "revoked"],
    }
    path = run_stage / SNAPSHOT
    save(path, snapshot)
    return {"profile": str(profile_path), "revision": profile["revision"], "sha256": digest(path.read_bytes())}


def read_snapshot(run):
    from research import SCHEMA as RUN_SCHEMA, load, require

    run = Path(run).expanduser().resolve()
    state = load(run / "run.json")
    require(state.get("schema_version") == RUN_SCHEMA and state.get("role") == "writer", "Expected a Writer task.")
    binding = state.get("author_memory")
    if not binding:
        return run, state, {"revision": None, "preferences": []}
    created = state["events"][0]["details"]
    path = run / SNAPSHOT
    require(path.is_file() and not path.is_symlink(), "Frozen Writer memory is missing.")
    raw = path.read_bytes()
    require(digest(raw) == binding["sha256"] == created.get("author_memory_sha256"), "Frozen Writer memory changed.")
    snapshot = json.loads(raw)
    require(snapshot["schema_version"] == SCHEMA and snapshot["revision"] == binding["revision"],
            "Unexpected Writer memory snapshot.")
    return run, state, snapshot


def braced_end(text, begin):
    depth = 1
    for token in re.finditer(r"\\.|[{}]", text[begin:]):
        depth += int(token[0] == "{") - int(token[0] == "}")
        if depth == 0:
            return begin + token.start()
    return None


def tex_units(raw):
    active = tex_without_comments(raw)
    units = {}
    proofs, abstracts, references = [list(pattern.finditer(active)) for pattern in (PROOFS, ABSTRACT, REFERENCES)]
    for match in [*proofs, *abstracts, *references]:
        phase = "proof" if match.re is PROOFS else ("abstract" if match.re is ABSTRACT else "references")
        prefix = active[:match.start()]
        labels = list(LABEL.finditer(prefix)) if phase == "proof" else []
        anchor = labels[-1][1] if labels else str(sum(row[0] == phase for row in units) + 1)
        key = (phase, anchor)
        if key in units:
            # A following proof can share the nearest earlier label.
            key = (phase, f"{anchor}/{sum(row[0] == phase for row in units) + 1}")
        units[key] = (match.start(), match.end())
    masked = list(active)
    for start, stop in units.values():
        masked[start:stop] = "".join("\n" if c == "\n" else " " for c in active[start:stop])
    prose = "".join(masked)
    sections = [(m, braced_end(prose, m.end())) for m in HEADINGS.finditer(prose)]
    sections = [(m, end) for m, end in sections if end is not None]
    for index, (heading, end) in enumerate(sections):
        start = heading.end()
        limit = sections[index + 1][0].start() if index + 1 < len(sections) else len(prose)
        body_start = end + 1
        body = prose[body_start:limit]
        label = re.match(r"\s*\\label\{([^{}]+)\}", body)
        anchor = label[1] if label else str(index + 1)
        units["section-title", anchor] = (start, end)
        title = compact(prose[start:end]).lower()
        phase = ("introduction" if "introduct" in title else
                 "preliminaries" if re.search(r"preliminar|background|notation|setup", title) else
                 "conclusion" if "conclusion" in title else "section-opening")
        if label:
            body_start += label.end()
            body = body[label.end():]
        end_of_text = re.search(r"\\(?:end\{document\}|bibliography\b|printbibliography\b|appendix\b)", body)
        if end_of_text:
            body = body[:end_of_text.start()]
        boundary = re.search(r"\\begin\{", body)
        opening = body[:boundary.start()] if boundary else body
        paragraph_text = opening if phase == "section-opening" else body
        paragraphs = list(re.finditer(r"\S.*?(?=\n[ \t]*\n|\Z)", paragraph_text, re.S))
        if phase == "section-opening":
            paragraphs = paragraphs[:1]
        if not paragraphs and phase == "section-opening":
            units[phase, anchor + "/1"] = (body_start, body_start)
        for number, paragraph in enumerate(paragraphs, 1):
            units[phase, f"{anchor}/{number}"] = (body_start + paragraph.start(), body_start + paragraph.end())
        if phase != "section-opening":
            continue
        body_prose = STATEMENT.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), body)
        opening_end = paragraphs[0].end() if paragraphs else 0
        body_paragraphs = [p for p in re.finditer(r"\S.*?(?=\n[ \t]*\n|\Z)", body_prose, re.S)
                           if p.start() >= opening_end and not p[0].startswith("\\")]
        for number, paragraph in enumerate(body_paragraphs, 1):
            units["body", f"{anchor}/{number}"] = (body_start + paragraph.start(), body_start + paragraph.end())
    return active, units


def snippets(before, after):
    if max(len(before), len(after)) <= 1200:
        return before, after
    # Quote a small paired window from a long paragraph or proof.
    left, right = before.split(), after.split()
    changes = [op for op in SequenceMatcher(None, left, right, autojunk=False).get_opcodes() if op[0] != "equal"]
    _, first_l, _, first_r, _ = changes[0]
    _, _, last_l, _, last_r = changes[-1]
    return (" ".join(left[max(0, first_l - 8):min(last_l + 8, first_l + 100)]),
            " ".join(right[max(0, first_r - 8):min(last_r + 8, first_r + 100)]))


def classify(phase, before, after):
    if phase == "abstract" and not RESULT_VERB.search(before) and RESULT_VERB.search(after):
        return ("result-attribution", "摘要陈述本文取得的结果", "用与实际贡献对应的第一人称动词明确归属及必要条件。",
                ["prove", "show", "result", "establish", "characterization", "construct"], True)
    if phase == "abstract" and re.search(r"\bnew proof\b", after, re.I) and not re.search(r"\bnew proof\b", before, re.I):
        return ("new-proof-attribution", "摘要的贡献是对既有定理给出新证明", "明确称为新证明，并保留既有结果的归属。",
                ["proof", "theorem", "known"], True)
    if phase == "abstract" and RESEARCH_CONTEXT.search(after) and not RESEARCH_CONTEXT.search(before):
        return ("problem-context", "摘要结尾回答一个已明确出处和学科背景的公开问题",
                "用具体的研究背景和问题表述交代本文解决了什么，保留能核实的归属与贡献范围。",
                ["open", "question", "problem", "abstract", "long-standing"], True)
    if phase == "introduction" and RESULT_DESCRIPTION.search(after) and not RESULT_DESCRIPTION.search(before):
        return ("spell-out-main-result", "引言用自然语言预告主定理，概括性术语未交代其假设或结论",
                "简洁交代对象、假设与结论，明确特例增加了什么；核对与正式定理的对应。",
                ["main", "theorem", "result", "introduction", "hypothesis", "condition", "scope"], True)
    if phase == "section-title" and GENERIC_TITLE.fullmatch(before) and not GENERIC_TITLE.fullmatch(after):
        return ("specific-title", "标题可以由本节的实际数学结果或构造命名", "用具体数学内容命名章节。",
                sorted(words(before)), True)
    if phase == "section-opening" and len(words(after)) > 4 and (
            not before or re.search(r"\b(?:this|the next) section\b|\bwe (?:show|prove|begin|study)\b", after, re.I)
            and not re.search(r"\b(?:this|the next) section\b|\bwe (?:show|prove|begin|study)\b", before, re.I)):
        return ("purpose-opening", "技术章节开头需要交代本节的作用", "在编号条目前简洁说明本节建立什么以及与论证的联系。",
                ["prove", "section", "construct", "result", "theorem"], True)
    if phase == "proof" and FILLER.search(before) and not FILLER.search(after):
        return ("concrete-inference", "证明中的笼统过渡遮蔽了实际推断", "用确切前提、所用引理或实际数学操作表达该推断。",
                sorted(words(FILLER.search(before)[0]) | {"lemma", "since", "proof", "follows"}), True)
    removed = words(before) - words(after)
    added = words(after) - words(before)
    terms = sorted(removed | added)[:18] or sorted(words(before) & words(after))[:18]
    return (key_of("edit-pattern", sorted(removed), sorted(added), terms),
            "相同阶段且段落作用和措辞与作者改稿例相近",
            "参照作者实际选用的表达方式，使用本稿的对象、条件和证据。", terms, False)


def extract(before_raw, after_raw, before_file, after_file):
    before, before_units = tex_units(before_raw)
    after, after_units = tex_units(after_raw)
    changes = []
    for (phase, anchor), (new_start, new_stop) in after_units.items():
        old = before_units.get((phase, anchor))
        if old is None:
            continue
        old_start, old_stop = old
        left, right = compact(before[old_start:old_stop]), compact(after[new_start:new_stop])
        if left == right or not words(right):
            continue
        # These are examples of author edits. Only equivalent protected TeX
        # fragments can automatically support a reusable style preference.
        comparable = ([compact(m[0]) for m in PROTECTED.finditer(left)] ==
                      [compact(m[0]) for m in PROTECTED.finditer(right)])
        rule, when, instruction, terms, recognized = classify(phase, left, right)
        if not comparable:
            continue
        shared = words(left) & words(right)
        if left and not recognized and len(shared) * 2 < min(len(words(left)), len(words(right))):
            # An ordinal can move when an author inserts a new paragraph.
            continue
        left_example, right_example = snippets(left, right)
        changes.append({
            "stage": phase, "anchor": anchor, "rule": rule, "when": when, "instruction": instruction,
            "terms": terms, "recognized": recognized,
            "before": {"file": before_file, "line": before.count("\n", 0, old_start) + 1,
                       "sha256": digest(before_raw.encode()), "text": left_example},
            "after": {"file": after_file, "line": after.count("\n", 0, new_start) + 1,
                      "sha256": digest(after_raw.encode()), "text": right_example},
        })
    return changes


def tex_files(root):
    if root.is_file():
        return {root.name: root} if root.suffix.lower() == ".tex" else {}
    return {p.relative_to(root).as_posix(): p for p in sorted(root.rglob("*.tex"))
            if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(root)}


def matching_sources(originals, revisions):
    pairs = [(name, name) for name in sorted(originals.keys() & revisions.keys())]
    if len(originals) == len(revisions) == 1:
        return [(next(iter(originals)), next(iter(revisions)))]
    used_left, used_right = ({a for a, _ in pairs}, {b for _, b in pairs})
    for right in sorted(revisions.keys() - used_right):
        basename = Path(right).name
        same_name = [left for left in originals if Path(left).name == basename]
        if len(same_name) == 1 and same_name[0] not in used_left:
            if sum(Path(name).name == basename for name in revisions) == 1:
                pairs.append((same_name[0], right))
    return pairs


def capture(run, *, before, after, author_source, manuscript=None, genre="mathematics", venue=None, local_only=False):
    from research import locked, now, require, state_of

    run, state = state_of(run)
    require(state["role"] == "writer", "Expected a Writer task.")
    binding = state.get("author_memory")
    require(binding, "This task has no author-memory profile.")
    require(author_source and author_source.strip(), "Identify the author's actual returned edit and its provenance.")
    require(genre.strip(), "Specify a nonempty manuscript genre.")
    if before == "input":
        original = run / "input"
        baseline = state["input"]["sha256"]
    else:
        record = state["artifacts"].get(before)
        require(record and record["kind"] == "checkpoint", "Choose the frozen input or an actual Writer checkpoint.")
        original = run / record["path"]
        baseline = record["sha256"]
    returned = Path(after).expanduser().resolve()
    originals, revisions = tex_files(original), tex_files(returned)
    pairs = matching_sources(originals, revisions)
    require(pairs, "The author return has no matching TeX source. Supply a matching file or project.")

    changes, versions = [], []
    for left, right in pairs:
        a = originals[left].read_bytes().decode("utf-8")
        b = revisions[right].read_bytes().decode("utf-8")
        versions.append({"before": left, "before_sha256": digest(a.encode()),
                         "after": right, "after_sha256": digest(b.encode())})
        changes.extend(extract(a, b, str(originals[left]), str(revisions[right])))
    name = compact(manuscript or state["title"])
    scope = {"genre": genre.strip().casefold(), "venue": compact(venue or ""),
             "manuscript": name if local_only else ""}
    edit_id = key_of("EDIT", name, versions)
    profile_path = Path(binding["profile"])
    with locked(profile_path.parent):
        profile = load_profile(profile_path)
        if edit_id not in profile["edits"]:
            for item in changes:
                item["id"] = key_of("CASE", edit_id, item["stage"], item["anchor"], item["before"]["file"])
            profile["edits"][edit_id] = {
                "id": edit_id, "run_id": state["id"], "manuscript": name, "baseline_sha256": baseline,
                "author_source": author_source.strip(), "recorded_at": now(), "scope": scope,
                "versions": versions, "cases": changes, "processed": False,
            }
            save_profile(profile_path, profile)
        return profile["edits"][edit_id]


def completed_paper(run, state):
    from research import require, valid_id

    export = next((row for row in state.get("exports", []) if "completed_new_paper" in row), None)
    if export is None:
        return None
    paper_id = valid_id(export["completed_new_paper"])
    export_id = valid_id(export["id"])
    path = run / "exports" / export_id / "manifest.json"
    raw = path.read_bytes()
    require(digest(raw) == export["manifest_sha256"], "Completed Writer export manifest changed.")
    receipt = json.loads(raw)
    require(receipt.get("kind") == "writer_delivery" and receipt.get("run_id") == state["id"]
            and receipt.get("completed_new_paper") == paper_id and receipt.get("id") == export_id,
            "Completed new paper must match its Writer export.")
    return {"paper_id": paper_id, "title": state["title"], "run_id": state["id"], "export_id": export_id,
            "subject": receipt["subject_id"], "subject_sha256": receipt["subject_sha256"],
            "completed_at": receipt["created_at"]}


def review_author_evidence(profile):
    missing, duplicates, similar = [], [], {}
    examined = 0
    for preference in profile["preferences"].values():
        if preference["status"] == "revoked":
            continue
        examined += 1
        pid = preference["id"]
        condition = key_of("condition", preference["stage"], preference["scope"],
                           compact(preference["when"]).casefold(), sorted(set(preference["terms"])))
        similar.setdefault(condition, []).append(pid)
        distinct = {}
        for example in preference["examples"]:
            evidence = key_of("source", example["author_source"], example["before"], example["after"])
            if evidence in distinct:
                duplicates.append({"preference": pid, "kept": distinct[evidence]["id"], "duplicate": example["id"]})
                continue
            distinct[evidence] = example
            for version in ("before", "after"):
                file = example[version]["file"]
                if not Path(file).is_file():
                    missing.append({"preference": pid, "example": example["id"], "version": version, "file": file})
        preference["examples"] = list(distinct.values())
    return {"preferences_reviewed": examined, "duplicate_examples": duplicates, "missing_sources": missing,
            "similar_preferences": [ids for ids in similar.values() if len(ids) > 1]}


def register_completed_paper(profile, paper):
    from research import now

    maintenance = profile["maintenance"]
    completed = maintenance["completed_papers"]
    if paper is None or paper["paper_id"] in completed:
        return False, None
    if any(item["subject_sha256"] == paper["subject_sha256"] for item in completed.values()):
        return False, None
    sequence = len(completed) + 1
    completed[paper["paper_id"]] = paper | {"sequence": sequence}
    if sequence % PAPERS_PER_REVIEW:
        return True, None
    papers = [value for value in completed.values() if value["sequence"] > sequence - PAPERS_PER_REVIEW]
    batch = {"number": sequence // PAPERS_PER_REVIEW, "time": now(), "profile_revision": profile["revision"] + 1,
             "papers": papers, **review_author_evidence(profile)}
    maintenance["batches"].append(batch)
    return True, batch


def maintenance_status(profile):
    maintenance = profile["maintenance"]
    count = len(maintenance["completed_papers"])
    return {"papers_per_review": PAPERS_PER_REVIEW, "completed_papers": count,
            "papers_since_review": count % PAPERS_PER_REVIEW, "batches": maintenance["batches"]}


def finish(run):
    from research import locked, now

    run, state, _ = read_snapshot(run)
    if not state.get("author_memory"):
        return {"learned_edits": 0, "preferences": []}
    path = Path(state["author_memory"]["profile"])
    paper = completed_paper(run, state)
    if not paper and not path.is_file():
        return {"learned_edits": 0, "preferences": [], "revision": 0}
    new_edits, changed = 0, set()
    with locked(path.parent):
        profile = load_profile(path)
        for edit in profile["edits"].values():
            if edit["processed"] or edit["run_id"] != state["id"]:
                continue
            for case in edit["cases"]:
                pid = key_of("PREF", case["stage"], case["rule"], edit["scope"])
                pref = profile["preferences"].setdefault(pid, {
                    "id": pid, "stage": case["stage"], "scope": edit["scope"], "when": case["when"],
                    "instruction": case["instruction"], "status": "active" if case["recognized"] else "candidate",
                    "terms": [], "examples": [], "history": [],
                })
                pref["terms"] = sorted(set(pref["terms"]) | set(case["terms"]))
                pref["examples"].append({
                    "id": case["id"], "edit_id": edit["id"], "run_id": edit["run_id"], "manuscript": edit["manuscript"],
                    "author_source": edit["author_source"], "anchor": case["anchor"],
                    "before": case["before"], "after": case["after"],
                })
                if pref["status"] == "candidate" and len({e["manuscript"] for e in pref["examples"]}) > 1:
                    pref["status"] = "active"
                pref["history"].append({"action": "learned", "time": now(), "edit_id": edit["id"]})
                changed.add(pid)
            edit["processed"] = True
            new_edits += 1
        counted, batch = register_completed_paper(profile, paper)
        if new_edits or counted:
            save_profile(path, profile)
        return {"learned_edits": new_edits, "preferences": [
            {k: profile["preferences"][pid][k] for k in ("id", "stage", "status", "when", "instruction")}
            for pid in sorted(changed)
        ], "revision": profile["revision"], "paper_counted": counted,
            "papers_since_review": maintenance_status(profile)["papers_since_review"], "maintenance_batch": batch}


def recall(run, *, stage, genre="mathematics", venue="", query="", limit=6):
    from research import require

    _, state, snapshot = read_snapshot(run)
    require(stage in STAGES and 1 <= limit <= 15, "Choose a Writer stage and between 1 and 15 preferences.")
    requested = words(query)
    matches = []
    for row in snapshot["preferences"]:
        scope = row["scope"]
        if (row["stage"] != stage or scope["genre"] != genre.strip().casefold()
                or scope["venue"] and scope["venue"].casefold() != compact(venue).casefold()
                or scope["manuscript"] and scope["manuscript"].casefold() != compact(state["title"]).casefold()):
            continue
        overlap = len(requested & set(row["terms"]))
        if row["status"] == "candidate" and not overlap:
            continue
        examples = sorted(row["examples"], key=lambda e: len(
            requested & (words(e["before"]["text"]) | words(e["after"]["text"]))), reverse=True)
        score = (row["status"] == "active", overlap, len({item["manuscript"] for item in examples}), row["id"])
        matches.append((score, {k: row[k] for k in ("id", "stage", "scope", "when", "instruction", "status")}
                        | {"examples": examples[:2]}))
    return {"revision": snapshot["revision"], "stage": stage,
            "preferences": [row for _, row in sorted(matches, reverse=True)[:limit]]}


def record_usage(run, stage, subject, preferences, *, genre="mathematics", venue="", query="", basis):
    from research import locked, now, require, verify_tree

    run, state, snapshot = read_snapshot(run)
    require(state.get("author_memory") and basis.strip(), "Record the concrete application in this Writer task.")
    record = state["artifacts"].get(subject)
    require(record and record["kind"] == "checkpoint", "Record use against an actual candidate checkpoint.")
    verify_tree(run / record["path"], record)
    offered = {row["id"] for row in recall(run, stage=stage, genre=genre, venue=venue, query=query, limit=15)["preferences"]}
    require(preferences and set(preferences) <= offered, "Record only preferences retrieved for this phase and scope.")
    path = Path(state["author_memory"]["profile"])
    with locked(path.parent):
        profile = load_profile(path)
        require(set(preferences) <= profile["preferences"].keys(), "Historical preferences are missing from the profile.")
        changed = False
        for pid in sorted(set(preferences)):
            uid = key_of("USE", state["id"], stage, subject, pid)
            if uid not in profile["uses"]:
                profile["uses"][uid] = {
                    "preference": pid, "run_id": state["id"], "manuscript": state["title"], "stage": stage,
                    "subject": subject, "subject_sha256": record["sha256"], "revision": snapshot["revision"],
                    "basis": basis.strip(), "time": now(),
                }
                changed = True
        if changed:
            save_profile(path, profile)
        return {"revision": snapshot["revision"], "recorded": sorted(set(preferences))}


def view(path=DEFAULT_PROFILE):
    profile = load_profile(path)
    rows = sorted(profile["preferences"].values(), key=lambda row: (row["stage"], row["id"]))
    return {"revision": profile["revision"], "maintenance": maintenance_status(profile), "preferences": [
        row | {"uses": [entry for entry in profile["uses"].values() if entry["preference"] == row["id"]]}
        for row in rows
    ]}


def revoke(path, preference):
    from research import locked, now, require

    path = Path(path)
    with locked(path.parent):
        profile = load_profile(path)
        require(preference in profile["preferences"], "Unknown Writer preference.")
        row = profile["preferences"][preference]
        if row["status"] != "revoked":
            row["status"] = "revoked"
            row["history"].append({"action": "revoked", "time": now()})
            save_profile(path, profile)
    return view(path)


def add_cli(parent):
    cli = parent.add_parser("writer-memory", help="Record author edits and use Writer's cross-manuscript preferences")
    commands = cli.add_subparsers(dest="memory_action", required=True)
    capture_parser = commands.add_parser("capture")
    capture_parser.add_argument("run")
    capture_parser.add_argument("--before", required=True, help="Frozen input or actual candidate checkpoint")
    capture_parser.add_argument("--after", required=True, help="Author-returned TeX file or project")
    capture_parser.add_argument("--author-source", required=True, help="Evidence that identifies the actual author edit")
    capture_parser.add_argument("--manuscript")
    capture_parser.add_argument("--genre", default="mathematics")
    capture_parser.add_argument("--venue")
    capture_parser.add_argument("--local-only", action="store_true")
    commands.add_parser("finish").add_argument("run")
    for name in ("recall", "use"):
        command = commands.add_parser(name)
        command.add_argument("run")
        command.add_argument("--stage", required=True, choices=STAGES)
        command.add_argument("--genre", default="mathematics")
        command.add_argument("--venue", default="")
        command.add_argument("--query", default="")
        if name == "use":
            command.add_argument("--subject", required=True)
            command.add_argument("--preference", action="append", required=True)
            command.add_argument("--basis", required=True)
        else:
            command.add_argument("--limit", type=int, default=6)
    for name in ("list", "revoke"):
        command = commands.add_parser(name)
        command.add_argument("--profile", type=Path, default=DEFAULT_PROFILE)
        if name == "revoke":
            command.add_argument("preference")


def run_cli(args):
    values = vars(args).copy()
    values.pop("action")
    action = values.pop("memory_action")
    if action == "capture":
        edit = capture(**values)
        return {k: edit[k] for k in ("id", "run_id", "author_source", "scope", "versions", "processed")} | {
            "case_count": len(edit["cases"]), "stages": sorted({case["stage"] for case in edit["cases"]}),
        }
    if action == "finish":
        return finish(**values)
    if action == "recall":
        return recall(**values)
    if action == "use":
        values["preferences"] = values.pop("preference")
        return record_usage(**values)
    if action == "list":
        return view(args.profile)
    return revoke(args.profile, args.preference)
