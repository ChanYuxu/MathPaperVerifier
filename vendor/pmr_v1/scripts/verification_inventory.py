"""Independent, source-first census and comparison for whole-paper Verifier runs."""
from bisect import bisect_right
from pathlib import Path
import re
import subprocess

import research as records
from verification_evidence import FrozenSources, array, dictionary, need, text
from verification_impact import fingerprint
from verification_task import read_task
from source_display import tex_without_comments


SCHEMA = "pmr-verifier-section-inventory/1"
KIND = "section-inventory-observations"
HEAD = re.compile(r"\\(chapter|section|subsection|subsubsection)\*?\s*(?:\[[^\]\n]*\])?\s*\{([^}\n]*)\}|\\appendix\b")
THEOREM = re.compile(r"\\newtheorem\*?\s*\{([\w*@-]+)\}")
ENV = re.compile(r"\\(begin|end)\s*\{([\w*@-]+)\}")
COMMON = {"theorem", "lemma", "proposition", "corollary", "definition", "claim", "thm", "lem", "prop", "cor", "defn"}


def enabled(run, state):
    return ("verification_inventory.py" in state.get("rules", {}).get("files", {})
            and state.get("custody") is not None and (read_task(run, state) or {}).get("scope") == "whole-paper")


def source_packet(run, state):
    source = FrozenSources(run, state)
    files = state["input"]["files"]
    names = [name for name in sorted(files) if Path(name).suffix.lower() == ".tex"]
    fallback = not names
    if fallback:
        names = [name for name in sorted(files) if Path(name).suffix.lower() in {".pdf", ".txt", ".md", ".ltx"}]
    need(names, "A section census needs a frozen manuscript file.")
    texts = {}
    environments = set(COMMON)
    for name in names:
        raw, _, _ = source.file(name)
        if not fallback:
            original = raw.decode("utf-8")
            visible = tex_without_comments(original)
            texts[name] = original, visible
            environments.update(THEOREM.findall(visible))

    sections = {}
    for name in names:
        if fallback:
            if Path(name).suffix.lower() == ".pdf":
                raw, _, digest = source.file(name)
                metadata = subprocess.run(["pdfinfo", "-"], input=raw, capture_output=True, check=True, timeout=20)
                pages = re.search(rb"(?m)^Pages:\s+(\d+)\s*$", metadata.stdout)
                need(pages and int(pages[1]) > 0, f"{name}: physical page count is unavailable.")
                for page in range(1, int(pages[1]) + 1):
                    sections[f"{name}@page-{page}"] = {"file": name, "file_sha256": digest,
                        "heading": f"Page {page}", "page": page, "start": None, "end": None, "candidates": {}}
                continue
            sections[f"{name}@0"] = {"file": name, "file_sha256": files[name]["sha256"],
                "heading": Path(name).name, "line": None, "start": None, "end": None, "candidates": {}}
            continue
        original, visible = texts[name]
        # Offsets are in the actual UTF-8 file, including comments and macros.
        offsets = [0]
        for char in original:
            offsets.append(offsets[-1] + len(char.encode("utf-8")))
        newlines = [m.start() for m in re.finditer("\n", original)]
        starts = [(0, "Opening text")] + [
            (m.start(), m[2] or "Appendix") for m in HEAD.finditer(visible)]
        if len(starts) > 1 and starts[1][0] == 0:
            starts.pop(0)
        bounds = [offset for offset, _ in starts] + [len(original)]
        logical = []
        for index, (start, heading) in enumerate(starts):
            end = bounds[index + 1]
            if end <= start:
                continue
            row = {"file": name, "file_sha256": files[name]["sha256"], "heading": heading,
                   "line": bisect_right(newlines, start - 1) + 1, "start": offsets[start],
                   "end": offsets[end], "candidates": {}}
            sections[f"{name}@{offsets[start]}"] = row
            logical.append(row)
        opened = {}
        section_starts = [row["start"] for row in logical]
        for token in ENV.finditer(visible):
            variant, env = token.groups()
            if env not in environments and env.removesuffix("*") not in environments:
                continue
            if variant == "begin":
                opened.setdefault(env, []).append(token.start())
            elif opened.get(env):
                position = opened[env].pop()
                start = offsets[position]
                row = logical[bisect_right(section_starts, start) - 1]
                row["candidates"][f"{name}@{start}"] = {"kind": env, "start": start, "end": offsets[token.end()],
                    "line": bisect_right(newlines, position - 1) + 1}
        for env, positions in opened.items():
            for position in positions:
                start = offsets[position]
                row = logical[bisect_right(section_starts, start) - 1]
                row["candidates"][f"{name}@{start}"] = {"kind": env, "start": start, "end": row["end"],
                    "line": bisect_right(newlines, position - 1) + 1, "end_unresolved": True}
    need(sections, "The frozen manuscript has no sections to review.")
    binding = {"schema_version": SCHEMA, "run_id": state["id"], "input_sha256": state["input"]["sha256"],
               "entrypoint": state["input"].get("entrypoint", {}).get("path"), "sections": sections}
    return binding | {"sha256": fingerprint(binding)}


def overlap(left, right):
    if any(left.get(key) != right.get(key) for key in ("file", "file_sha256", "page")):
        return False
    if left.get("page") is not None:
        lx, ly, lw, lh = left["box"]
        rx, ry, rw, rh = right["box"]
        return lx < rx + rw and rx < lx + lw and ly < ry + rh and ry < ly + lh
    return left["start"] < right["end"] and right["start"] < left["end"]


def observations(run, state, raw):
    packet = source_packet(run, state)
    raw = dictionary(raw, "Section observations")
    need(raw.get("inventory_sha256") == packet["sha256"], "The independent census must bind the frozen source packet.")
    sections = dictionary(raw.get("sections"), "Independent section observations")
    need(sections.keys() == packet["sections"].keys(), "Review each frozen section exactly once.")
    sources = FrozenSources(run, state)
    normalized, item_ids = {}, set()
    for sid, section in packet["sections"].items():
        row = dictionary(sections[sid], "Section observation")
        reason = text(row.get("reason"), "Section inspection reason")
        items = {}
        for nid, value in dictionary(row.get("items"), "Independently discovered items").items():
            entry = dictionary(value, "Observed mathematical item")
            records.valid_id(nid)
            need(nid not in item_ids, "Repeat an independent item ID only in the edge list.")
            span = sources.span(entry["source"])
            need(span["artifact"] is None and span["file"] == section["file"]
                 and span.get("page") == section.get("page")
                 and (section["start"] is None or section["start"] <= span["start"] < section["end"]),
                 f"{nid}: the observed item is outside the frozen section.")
            items[nid] = {"source": span, "kind": text(entry.get("kind"), "Observed mathematical kind")}
            item_ids.add(nid)
        coverage = dictionary(row.get("candidates"), "Syntactic candidate dispositions")
        need(coverage.keys() == section["candidates"].keys(), f"{sid}: dispose of every scanned candidate.")
        for key, value in coverage.items():
            decision = dictionary(value, "Syntactic candidate disposition")
            candidate = section["candidates"][key] | {field: section[field] for field in ("file", "file_sha256")}
            if "item" in decision:
                need(set(decision) == {"item"}, "A candidate disposition must name one item or one exclusion.")
                item = items.get(decision["item"])
                need(item and overlap(item["source"], candidate), f"{key}: candidate needs an overlapping observed item.")
            else:
                need(set(decision) == {"excluded"}, "A candidate disposition must name one item or one exclusion.")
                text(decision.get("excluded"), "Specific reason why the candidate is outside scope")
        normalized[sid] = {"reason": reason, "items": items, "candidates": coverage}
    edges = {}
    for value in array(raw.get("edges", []), "Observed dependencies"):
        edge = dictionary(value, "Observed dependency")
        owner, role, target = edge["node"], edge["role"], edge["requires"]
        need(owner in item_ids and target in item_ids and owner != target and role in {"statement", "proof"},
             "An independent edge must identify its two observed items and role.")
        key = owner, role, target
        need(key not in edges, "Duplicate independent dependency observation.")
        span = sources.span(edge["source"])
        need(span["artifact"] is None, "An independent edge needs original source evidence.")
        edges[key] = {"node": owner, "role": role, "requires": target, "source": span,
                      "reason": text(edge.get("reason"), "Observed dependency reason")}
    return {"inventory_sha256": packet["sha256"], "input_sha256": state["input"]["sha256"],
            "sections": normalized, "edges": [edges[key] for key in sorted(edges)]}


def save_observations(args):
    from verification_interface import save_record

    with records.locked(args.run):
        run, state = records.state_of(args.run)
        need(state["role"] == "verifier" and enabled(run, state), "Use a current whole-paper Verifier run.")
        raw = records.load(args.file)
        value = observations(run, state, raw)
        return save_record(run, state, KIND, records.session_id(args.session), value,
                           {"inventory_sha256": value["inventory_sha256"]})


def validate_graph_review(run, state, subject, report, evidence, review, reviewer):
    if not enabled(run, state):
        return
    need(report["coverage"]["complete"] is True, "Complete the whole-paper census before approving the graph.")
    entry = dictionary(review.get("section_inventory"), "Independent section census comparison")
    aid = entry.get("observations")
    observed = state["artifacts"].get(aid, {})
    need(observed.get("kind") == KIND and observed["producer_session_id"] == reviewer
         and state["artifacts"][subject]["producer_session_id"] != reviewer,
         "Bind the independent reviewer's own source-first observations.")
    need((review.get("evidence_hashes") or {}).get(aid) == observed["sha256"],
         "Bind the frozen section observation artifact in the review evidence.")
    saved = records.artifact_json(run, state, aid, unique_keys=True)
    need(saved["input_sha256"] == state["input"]["sha256"]
         and saved["inventory_sha256"] == source_packet(run, state)["sha256"],
         "Independent observations refer to a different source census.")
    items = {nid: item for section in saved["sections"].values() for nid, item in section["items"].items()}
    mapping = dictionary(entry.get("matches"), "Observation-to-graph mapping")
    kinds = {node["id"]: node["kind"] for node in report["nodes"]}
    need(mapping.keys() == items.keys() and len(mapping) == len(evidence["statements"])
         and set(mapping.values()) == evidence["statements"].keys(),
         "Every independently observed item and graph item needs an explicit match.")
    for observed_id, nid in mapping.items():
        need(items[observed_id]["kind"] == kinds[nid], f"{nid}: the independent item kind differs from the graph.")
        need(any(overlap(items[observed_id]["source"], span) for span in evidence["statements"][nid]),
             f"{nid}: graph source does not overlap its independent observation.")
    actual_edges = {(mapping[row["node"]], row["role"], mapping[row["requires"]]) for row in saved["edges"]}
    expected_edges = {(nid, role, dep) for nid, roles in evidence["dependency_roles"].items()
                      for role, deps in roles.items() for dep in deps}
    if actual_edges != expected_edges:
        missing = sorted(actual_edges - expected_edges)[:10]
        extra = sorted(expected_edges - actual_edges)[:10]
        raise ValueError(f"Independent statement/proof edges differ from the graph. "
                         f"Missing from graph: {missing}. Unconfirmed graph edges: {extra}.")
    return observed["sha256"]


def add_cli(sub):
    packet = sub.add_parser("section-inventory", help="Read a source-only section census packet")
    packet.add_argument("run")
    save = sub.add_parser("section-inventory-save", help="Freeze a source-first reviewer's independent observations")
    save.add_argument("run")
    save.add_argument("--file", required=True, type=Path)
    save.add_argument("--session")
