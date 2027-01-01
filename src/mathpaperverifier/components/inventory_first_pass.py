"""Preflight the source authors' own assertions. Hints never supply verdicts."""
from bisect import bisect_right
from collections import defaultdict
import re

from ..core.traversal import reachable, source_parents
from ..core.contracts import ContractError
from ..core.files import inside
from ..core.source import passage_identity, reference_occurrences, verify_reference


# Conservative cues for in-prose notation: conspicuous indexed forms or
# parameterized heads. A repeated glyph alone cannot establish a dependency.
_NOTATION = re.compile(
    r"(?:\\\(|(?<!\\)\$(?!\$))\s*"
    r"(?P<term>(?P<head>\\[a-zA-Z]+|[a-zA-Z][a-zA-Z0-9]*)\s*"
    r"(?P<form>\([^()\n$]{1,90}\)|[\^_]\s*\{\s*\[[^]\n$]{1,40}\]\s*\}))\s*"
    r"(?:\\\)|\$)\s*(?:denotes?|stands\s+for|is\s+defined\s+as|means|表示|代表)\b", re.I)


def notation_index(view, names):
    """Compute cross-window locations before any census or author has finished."""
    from .lean import source_display_tool

    result = []
    for name in sorted(names):
        if not name.endswith(".tex"):
            continue
        raw = source_display_tool().tex_without_comments(inside(view, name).read_text())
        breaks = [m.start() for m in re.finditer("\n", raw)]
        for match in _NOTATION.finditer(raw):
            head, form = match["head"], match["form"]
            pattern = (r"\s*\([^()\n$]{1,120}\)" if form.startswith("(") else
                       re.escape(form[0]) + r"\s*\{\s*\[[^]\n$]{1,60}\]\s*\}")
            prefix = r"(?<!\\)" if head.startswith("\\") else r"(?<![A-Za-z\\])"
            token = re.compile(prefix + re.escape(head) + pattern)
            uses = sorted({1 + bisect_right(breaks, m.start()) for m in token.finditer(raw)
                           if m.start() != match.start("term") and
                           (form[0] != "(" or form.count(",") == m[0].count(","))})
            if uses:
                result.append({"file": name, "term": match["term"], "line": 1 + bisect_right(breaks, match.start("term")),
                               "use_lines": uses})
    return result


_INTERNAL_REF = re.compile(r"\\(?:[cC]?ref|[cC]?pageref|autoref|eqref)\*?\s*\{")


_MATH_MARKER = re.compile(r"\$|\\[\[(]|\\begin\{(?:equation|align|gather|multline|displaymath)\*?\}")
_BINDING_CUE = re.compile(
    r"\b(?:define[d]?|denote[sd]?|put|set|let|write|choose|where|given by|introduce|interpret(?:ed)?)\b"
    r"|\b(?:with|for|if)\b[^.]{0,120}(?:=|:=|\\coloneqq)|\bare\s*[:.]?\s*$"
    r"|记作|定义|令|设为|取为", re.I)
_INFERENCE_CUE = re.compile(
    r"\b(?:hence|therefore|thus|consequently|it follows|implies|yields|shows? that|we obtain|in particular)\b"
    r"|从而|因此|推出|可得|于是", re.I)


def broad_observations(census):
    """Find possible nested objects or claims using only the reader's own source spans."""
    candidates = []
    for node in census["nodes"]:
        loc = node["source"]
        if loc["end_line"] - loc["start_line"] < 4:
            continue
        lines = loc["excerpt"].splitlines()
        cues = []
        for i, line in enumerate(lines):
            if not (_BINDING_CUE.search(line) or _INFERENCE_CUE.search(line)):
                continue
            if _MATH_MARKER.search(" ".join(lines[i:i+3])):
                cues.append(loc["start_line"] + i)
        if cues:
            candidates.append({"item": node["id"], "file": loc["file"],
                               "lines": [loc["start_line"], loc["end_line"]], "inspect_lines": cues})
    return candidates


_REFERENCE_CONTRIBUTION = re.compile(
    r"\b(?:attribut\w+|historical|distinguish\w*|contrast\w*|independent(?:ly)?\s+(?:of|from)|"
    r"(?:locally|explicitly|separately)\s+(?:prov\w*|deriv\w*)|local\s+(?:proof|derivation)|"
    r"compar(?:e|es|ing|ison)|motivat\w*|inspiration|credited?|terminology|"
    r"used?\s+(?:to\s+)?(?:obtain|infer|conclude)|appl(?:y|ies|ied)\s+(?:the|a|an))\b"
    r"|归因|对照|区分|自行推导|文内给出|独立于|得出|推得", re.I)


def reference_questions(census):
    """Point back to the reader's own account of use, without proposing a role."""
    return [{"number":n,"file":r["source"]["file"],
             "lines":[r["source"]["start_line"],r["source"]["end_line"]]}
            for n,r in enumerate(census.get("references",[]),1)
            if _REFERENCE_CONTRIBUTION.search(r["reason"])]


def census_notes(census, view, files):
    """Source-only questions, independent of any author registry or graph decisions."""
    from .lean import source_display_tool

    covered = defaultdict(set)
    bridges, prose, unobserved = [], [], []
    for node in census["nodes"]:
        for entry in [node, *node["clauses"], *node["risks"], *node["proof_steps"]]:
            loc = entry["source"]
            covered[loc["file"]].update(range(loc["start_line"], loc["end_line"] + 1))
        loc = node["source"]
        if (not node["proof_steps"] and len(node["clauses"]) > 1 and _INTERNAL_REF.search(loc["excerpt"])
                and re.search(r"=|\\(?:cong|iff|equiv|simeq)\b", loc["excerpt"])):
            bridges.append({"item": node["id"], "file": loc["file"], "lines": [loc["start_line"], loc["end_line"]]})
    for name in sorted(files):
        if not name.endswith(".tex"):
            continue
        text = source_display_tool().tex_without_comments(inside(view, name).read_text())
        lines = text.splitlines()
        begin = next((i for i, line in enumerate(lines, 1) if r"\begin{document}" in line), 0)
        # A broad proof step may cover the last paragraph of a proof that
        # states a new consequence. Compare statement spans separately.
        statements = set()
        for node in census["nodes"]:
            loc = node["source"]
            if loc["file"] == name:
                statements.update(range(loc["start_line"], loc["end_line"] + 1))
        first = begin + 1
        for end, line in enumerate([*lines[begin:], ""], first):
            stop = r"\begin{thebibliography}" in line or r"\end{document}" in line
            if line.strip() and not stop and end not in statements:
                continue
            chunk = "\n".join(lines[first - 1:end - 1])
            if first < end and _MATH_MARKER.search(chunk) and re.search(r"[a-zA-Z]{3}|[\u3400-\u9fff]{2}", re.sub(r"\\[a-zA-Z]+", "", chunk)):
                unobserved.append({"file": name, "lines": [first, end - 1]})
            if stop:
                break
            first = end + 1
        start = begin + 1
        for end, line in enumerate([*lines[begin:], ""], start):
            stop = r"\begin{thebibliography}" in line or r"\end{document}" in line
            if line.strip() and not stop and end not in covered[name]:
                continue
            if end > start:
                chunk = "\n".join(lines[start - 1:end - 1])
                if (_INTERNAL_REF.search(chunk) and re.search(r"\$|\\[\[(]", chunk)
                        and re.search(r"[a-zA-Z]{3}|[\u3400-\u9fff]{2}", chunk)):
                    prose.append({"file": name, "lines": [start, end - 1]})
            if stop:
                break
            start = end + 1
    return {"uncovered_reference_paragraphs": prose, "compound_transitions": bridges,
            "outside_observed_statements": unobserved, "nested_candidates": broad_observations(census),
            "reference_contributions":reference_questions(census),
            "advisory_only": True}


def window_notations(index, window):
    result = []
    for record in index:
        if record["file"] != window["file"]:
            continue
        uses = [n for n in record["use_lines"] if window["start_line"] <= n <= window["end_line"]]
        if window["start_line"] <= record["line"] <= window["end_line"]:
            result.append(record)
        elif uses:
            result.append({**record, "use_lines": uses})
    return result


def derive_reference_edges(inventory, view, references):
    """Project only an explicitly resolved operative occurrence into its stated role."""
    nodes = {n["id"]: n for n in inventory["nodes"]}
    labels = defaultdict(list)
    for n in inventory["nodes"]:
        if n["tex_label"]:
            labels[n["tex_label"]].append(n["id"])
    if not any(row["role"] in {"statement", "proof"} and row.get("resolved_node") in nodes and
               row["resolved_node"] != row["node"] and row["node"] in nodes and
               row["resolved_node"] not in nodes[row["node"]][row["role"] + "_dependencies"]
               for row in inventory["references"]):
        return []
    from .lean import source_display_tool

    render = source_display_tool()
    occurrences = defaultdict(list)
    for source in view.rglob("*.tex"):
        name = source.relative_to(view).as_posix()
        raw = inside(view, name).read_text()
        for match in re.finditer(r"\\label\s*\{\s*([^{}]+?)\s*\}", render.tex_without_comments(raw)):
            occurrences[match[1]].append((name, match.start(), match.end()))
    added = []
    for nid, node, candidate, rows in reference_occurrences(inventory, view, references):
        if len(rows) != 1 or candidate["command"].startswith("cite"):
            continue
        row = rows[0]
        target, role = row["resolved_node"], row["role"]
        if ("label_owner" in row or not target or target == nid or labels.get(candidate["target"]) != [target]
                or role not in {"statement", "proof"} or row.get("use") is not None):
            continue
        tag = candidate["target"]
        if len(occurrences[tag]) != 1:
            continue
        filename, left, right = occurrences[tag][0]
        file, start, end = passage_identity(nodes[target]["source"], view)
        if filename != file or not start <= left < right <= end:
            continue
        field = role + "_dependencies"
        if target in node[field]:
            continue
        proposal = {**node, field: node[field] + [target]}
        try:
            verify_reference(nid, proposal, candidate, rows, {candidate["target"]: target}, {}, view)
        except ContractError:
            continue
        # Never hide a conflicting edge by fixing a cycle on behalf of the author.
        seen = reachable([target], lambda key: (dep for dep in source_parents(nodes[key]) if dep in nodes))
        if nid in seen:
            continue
        node[field].append(target)
        added.append({"node": nid, "role": role, "target": target, "occurrence": candidate["id"],
                      "source": candidate["source"]})
    return added


def edge_hints(inventory, view, *, targets=None):
    """Compare each registered use against the exact receiving source passages."""
    wanted = None if targets is None else set(targets)
    uses = defaultdict(list)
    for origin in inventory["nodes"]:
        for entry in origin.get("sources", []):
            if entry["role"] == "use":
                span = entry["span"]
                file, start, end = passage_identity(span, view)
                uses[file].append((start, end, origin, [span["start_line"], span["end_line"]]))
    hints = []
    for node in inventory["nodes"]:
        if wanted is not None and node["id"] not in wanted:
            continue
        for field, role in (("source", "statement"), ("proof_source", "proof")):
            span = node.get(field)
            if not span or span["file"] not in uses:
                continue
            file, start, end = passage_identity(span, view)
            for left, right, origin, lines in uses[file]:
                aliases = {origin["id"], "line:" + str(origin["source"]["start_line"])}
                if origin.get("tex_label"):
                    aliases.add("label:" + origin["tex_label"])
                if (max(start, left) >= min(end, right) or origin["id"] == node["id"]
                        or aliases.intersection(node[role + "_dependencies"])):
                    continue
                hints.append({"node": node["id"], "role": role, "target": origin["id"], "use_lines": lines,
                              "origin_line": origin["source"]["start_line"], "reason": "registered_use_overlaps_" + role})
    return hints


def passage_hints(node, excluded, origins, view):
    """Surface boundary conflicts. Only the author can decide the meaning of a passage."""
    result = {}
    primary = node["source"]
    covered = [span for span in excluded if span["file"] == primary["file"]
               and span["start_line"] <= primary["end_line"] and primary["start_line"] <= span["end_line"]]
    if covered:
        _, a, b = passage_identity(primary, view)
        for span in covered:
            _, left, right = passage_identity(span, view)
            if max(left, a) < min(right, b):
                result.setdefault("statement_in_exclusion", []).append([span["start_line"], span["end_line"]])
    intervals = defaultdict(list)
    spans = [part["span"] for part in node.get("sources", []) if part["role"] == "proof"]
    proof = node.get("proof_source")
    if not node["proof_steps"] and not (proof and spans):
        return result
    primary_proof = passage_identity(proof, view) if proof else None
    if primary_proof:
        file, start, end = primary_proof
        intervals[file].append((start, end))
    for span in spans:
        name, left, right = passage_identity(span, view)
        intervals[name].append((left, right))
        if (primary_proof and name == file and left <= start < end <= right
                and (left, right) != (start, end)):
            result.setdefault("compare_enclosing_proof", []).append(
                {"file": name, "primary": [proof["start_line"], proof["end_line"]],
                 "supplement": [span["start_line"], span["end_line"]]})
    for i, step in enumerate(node["proof_steps"]):
        span = step["source"]
        file, a, b = passage_identity(span, view)
        cursor = a
        for left, right in sorted(intervals[file]):
            if left > cursor:
                break
            cursor = max(cursor, right)
        if cursor < b:
            result.setdefault("check_separate_proof_passage", []).append(step["id"])
        if i and _INTERNAL_REF.search(node["proof_steps"][i-1]["source"]["excerpt"]):
            previous = node["proof_steps"][i-1]
            loc = previous["source"]
            if (file == loc["file"] and span["start_line"] == loc["end_line"] + 1
                    and re.search(r"[a-zA-Z]$", loc["excerpt"].rstrip()) and re.match(r"\s*[a-z]", span["excerpt"])):
                result.setdefault("split_proof_sentence", []).append([previous["id"], step["id"]])
    hypotheses = [p["id"] for p in origins.get(node["id"], []) if p["kind"] == "hypothesis" and p.get("step")]
    if hypotheses:
        result["hypotheses_with_introducing_step"] = hypotheses
    return result


def inference_attention(node, checks, origins):
    """Locate independently examinable inputs/outputs. No judgment by syntax."""
    uncovered = []
    consumers = defaultdict(list)
    steps = node["proof_steps"]
    for step in steps:
        for name in step["premises"]:
            for premise in origins.get(name, []):
                if premise.get("node") == node["id"] and premise.get("step"):
                    consumers[premise["step"]].append(step["id"])
    for i,step in enumerate(steps):
        key = step["id"]
        if checks.get(key):
            continue
        cues = []
        span = step["source"]
        raw = span.get("excerpt", "")
        if _INTERNAL_REF.search(raw):
            cues.append("source_reference")
        if re.search(r"\\(?:\[|begin\{(?:equation|gather|align|displaymath|multline)\*?\})|\$\$", raw):
            cues.append("display")
        if len(step["premises"]) > 1:
            cues.append("combined_inputs")
        if consumers.get(key):
            cues.append("used_later")
        if i+1 == len(steps):
            cues.append("conclusion")
        if cues:
            uncovered.append({"node": node["id"], "step": key,
                              "passage": [span.get("file"), span["start_line"], span["end_line"]],
                              "compare": cues, "consumers": list(dict.fromkeys(consumers[key]))})
    return uncovered


def preflight_notes(candidate, view, *, targets=None):
    """One compact row per candidate item, including local contexts before the full join."""
    from .source_attention import permission_rows, priority_rows
    notes, attention = [], []
    origins = defaultdict(list)
    by_node = defaultdict(list)
    background = defaultdict(list)
    for ref in candidate.get("references", []):
        if ref["role"] == "background" and ref.get("resolved_node") and not ref.get("use"):
            background[ref["node"]].append(ref)
    excluded = [r["source"] for r in candidate.get("excluded", [])]
    for premise in candidate["premises"]:
        origins[premise["id"]].append(premise)
        by_node[premise["node"]].append(premise)
    for node in candidate["nodes"]:
        if targets is not None and node["id"] not in targets:
            continue
        row = passage_hints(node, excluded, by_node, view)
        if node["id"] in background and not node.get("proof_source"):
            # For notation and definition sources, check that an apparent
            # background mention really is independent of the stated context.
            known = {node["id"], *node.get("context_dependencies", []),
                     *node.get("statement_dependencies", []), *node.get("proof_dependencies", [])}
            for ref in background[node["id"]]:
                if ref["resolved_node"] not in known:
                    row.setdefault("compare_background_context", []).append(
                        {"target": ref["resolved_node"], "file": ref["source"]["file"],
                         "line": ref["source"]["start_line"]})
        checks = defaultdict(list)
        for check in node["required_checks"]:
            checks[check["step"]].append(check)
        attention.extend(inference_attention(node, checks, origins))
        by_goal = defaultdict(list)
        for clause in node["clauses"]:
            by_goal[clause["check"]].append(clause["id"])
        if None in by_goal:
            row["unbound_clauses"] = by_goal.pop(None)
        if shared := {key: ids for key, ids in by_goal.items() if len(ids) > 1}:
            row["shared_goals"] = shared
        if len(node["clauses"]) > 1 and node.get("statement_dependencies"):
            all_inputs = set(node["statement_dependencies"])
            matching = {r["id"] for r in checks[None] if r.get("kind") == "statement_clause"
                        and set(r["allowed_dependencies"]) == all_inputs}
            repeated = [c["id"] for c in node["clauses"] if c["check"] in matching]
            if len(repeated) > 1:
                row["clauses_with_all_statement_inputs"] = repeated
        earlier = set()
        for step in node["proof_steps"]:
            key = step["id"]
            linked = [origins[name][0] for name in step["premises"] if len(origins[name]) == 1]
            flags = {}
            if not step["premises"] and earlier:
                flags["no_registered_inputs"] = True
            if not checks[key] and (earlier or step["premises"]):
                flags["no_step_goal"] = True
            unresolved = [name for name in step["premises"] if len(origins[name]) != 1]
            if unresolved:
                flags["check_at_join"] = unresolved
            if local := [p["id"] for p in linked if p["kind"] == "earlier_result" and p["node"] == node["id"]
                         and p["step"] is not None and p["step"] not in earlier]:
                flags["origin_not_earlier"] = local
            used = {d for p in linked for d in p["dependencies"]}
            for check in checks[key]:
                if extra := sorted(set(check["allowed_dependencies"]) - used):
                    flags.setdefault("permissions_to_compare", {})[check["id"]] = extra
            if flags:
                row.setdefault("steps", []).append({"id": key, "line": step["source"]["start_line"], **flags})
            earlier.add(key)
        row.update(permission_rows(node, origins))
        if row:
            notes.append({"node": node["id"], **row})
    from .source_questions import author_questions
    return {"consumer_questions": author_questions(candidate, view, targets),
            "inferences_to_compare": sorted(attention, key=lambda r: -len(r["compare"])),
            "item_hints": notes, "reverse_use_hints": edge_hints(candidate, view, targets=targets),
            "high_impact": priority_rows(candidate["nodes"], targets=targets),
            "advisory_only": True}


def failed_draft_notes(candidate, view, references, fragments):
    """Show independent issues in the same failed preflight, without changing its verdict."""
    report = {}
    try:
        report["first_pass"] = preflight_notes(candidate, view)
    except (ContractError, FileNotFoundError) as error:
        report["first_pass_unavailable"] = str(error)
    if not fragments:
        return report
    from ..core.tex_proofs import named_proofs

    # Preview the new reference obligations on the exact printed proof.
    # The actual draft stays invalid. A user may still need to choose the
    # consuming step, the reference role and the dependency for each site.
    index = named_proofs(view)
    expected = {f["node"]: f["label"] for f in fragments}
    located = []
    for node in candidate["nodes"]:
        label = expected.get(node["id"])
        if label not in index or label != node.get("tex_label"):
            continue
        _, proof = index[label]
        text = inside(view, proof.file).read_text()
        span = {**proof.location(), "excerpt": text[proof.start:proof.end]}
        located.append({"id": node["id"], "source": span, "proof_source": None, "sources": []})
    subset = {"nodes": located, "references": [r for r in candidate["references"] if r["node"] in expected]}
    try:
        report["full_proof_reference_gaps"] = [
            {"node": nid, "occurrence": ref["id"], "target": ref["target"],
             "file": ref["source"]["file"], "line": ref["source"]["start_line"]}
            for nid, _, ref, bound in reference_occurrences(subset, view, references) if not bound]
    except (ContractError, FileNotFoundError) as error:
        report["full_proof_reference_diagnostics"] = str(error)
    return report
