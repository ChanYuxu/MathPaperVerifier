"""Parallel source authors submit disjoint inventories to one controller."""
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import replace
from itertools import chain
from pathlib import Path
import re

from ..runtime.usage import observed_usage
from .worker_tools import stage_tool
from .registry import AgentComponent
from ..core.contracts import ComponentInfo, Context, ContractError, Result, digest, load_json, require, write_json
from ..core.files import inside, file_sha256, read_json_at
from ..core.obligations import passage_review_rows, proof_passages
from ..core.policy import (
    citation_context_gaps, data, dependency_cycles, payload_path, source_span, unique,
    validate_input_uses, validate_inventory_node_fields, validate_inventory_node_obligations,
)
from ..core.schemas import SCHEMAS, validate
from ..runtime.process import run_independent
from ..runtime.process_slots import regional_launch
from .inventory_first_pass import derive_reference_edges, edge_hints, failed_draft_notes, notation_index, preflight_notes


class AmbiguousPremiseNames(ContractError):
    def __init__(self, groups):
        self.groups = groups
        super().__init__("A premise name has an ambiguous binding: " + ", ".join(g["id"] for g in groups))

    def by_region(self, drafts):
        owners = {n["id"]: window["index"] for window, draft in drafts for n in draft["nodes"]}
        issues = defaultdict(list)
        for group in self.groups:
            for region in sorted({owners[n] for n in group["nodes"]}):
                issues[region].append(group)
        return dict(issues)


def qualify_premise_names(registry):
    """The caller owns this joined copy. Never mutate a candidate on an ambiguous join."""
    definitions = defaultdict(list)
    for i, row in enumerate(registry["premises"]):
        definitions[row["id"]].append((row, "id", row["node"], row["step"], ["premises", i, "id"]))
    collisions = {name: rows for name, rows in definitions.items() if len(rows) > 1}
    if not collisions:
        return []

    steps = Counter()
    consumers = defaultdict(list)

    def record_list(values, node, step, path):
        for i, old in enumerate(values):
            consumers[old].append((values, i, node, step, [*path, i]))

    for n, node in enumerate(registry["nodes"]):
        for s, step in enumerate(node["proof_steps"]):
            steps[node["id"], step["id"]] += 1
            record_list(step["premises"], node["id"], step["id"], ["nodes", n, "proof_steps", s, "premises"])
            for j, binding in enumerate(step.get("input_uses", [])):
                consumers[binding["premise"]].append((binding, "premise", node["id"], step["id"],
                    ["nodes", n, "proof_steps", s, "input_uses", j, "premise"]))
    for i, use in enumerate(registry["citation_uses"]):
        # use.premises contains the cited hypotheses as prose. Only context contains IDs.
        record_list(use["context"], use["node"], use["step"], ["citation_uses", i, "context"])
    for i, ref in enumerate(registry["references"]):
        if old := ref.get("local_premise"):
            consumers[old].append((ref, "local_premise", ref["node"], ref.get("local_step"),
                                   ["references", i, "local_premise"]))

    # Keep unregistered consumers unregistered, even in the event of an ID collision.
    reserved = set(definitions) | set(consumers)
    changes = []
    audit = []
    ambiguous = []
    for old, rows in sorted(collisions.items()):
        uses = consumers[old]
        bindings = {(node, step) for _, _, node, step, _ in rows}
        reasons = []
        if len(bindings) != len(rows) or any(not step or steps[node, step] != 1 for node, step in bindings):
            reasons.append("Every declaration needs a distinct original node and proof-step scope.")
        if any((node, step) not in bindings for _, _, node, step, _ in uses):
            reasons.append("A consumer has no unique declaration in its own proof step.")
        direct = Counter((node, step) for _, _, node, step, path in uses if path[0] == "nodes" and path[-2] == "premises")
        if any(direct[pair] != 1 for pair in bindings):
            reasons.append("Every colliding declaration must appear exactly once in its own original inference.")
        names = {pair: old + "--" + digest([*pair, old])[:24] for pair in bindings}
        if len(set(names.values())) != len(names) or reserved.intersection(names.values()):
            reasons.append("A qualified name already has a registered or referenced meaning.")
        if reasons:
            ambiguous.append({"id": old, "nodes": sorted({node for _, _, node, _, _ in rows + uses}),
                              "records": [entry for entry, *_ in rows],
                              "consumers": [{"node": node, "step": step, "path": path} for _, _, node, step, path in uses],
                              "reasons": reasons,
                              "action": "Review the original steps and their consumers. Preserve all distinct claims, "
                                        "citations and routes. Supply explicit scoped bindings or report the ambiguity."})
            continue
        reserved.update(names.values())
        for entry, key, node, step, path in rows + uses:
            changes.append((entry, key, names[node, step]))
        for _, _, node, step, path in rows:
            audit.append({"old_id": old, "new_id": names[node, step], "node": node, "step": step, "declaration": path,
                          "consumers": [p for _, _, n, s, p in uses if n == node and s == step]})
    if ambiguous:
        raise AmbiguousPremiseNames(ambiguous)
    for entry, key, name in changes:
        entry[key] = name
    return sorted(audit, key=lambda row: (row["old_id"], row["node"], row["step"]))


class UnresolvedSourceAliases(ContractError):
    def __init__(self, aliases):
        self.aliases = aliases
        super().__init__("These cross-section targets need unique original items: " + ", ".join(sorted(aliases)))


def exact_alias_regions(aliases, windows, view):
    """Send an unregistered alias to its unique original source owner."""
    from .lean import source_display_tool

    entrypoint = windows[0]["file"]
    source = source_display_tool().tex_without_comments(inside(view, entrypoint).read_text())
    assignments = defaultdict(list)
    for alias, candidates in aliases.items():
        if candidates:
            return {}  # Competing authored interpretations need whole-registry adjudication.
        prefix, value = alias.split(":", 1)
        if prefix == "line":
            lines = [int(value)] if value.isdecimal() else []
        else:
            pattern = r"\\label\s*\{\s*" + re.escape(value) + r"\s*\}"
            lines = [source.count("\n", 0, match.start()) + 1 for match in re.finditer(pattern, source)]
        if len(lines) != 1:
            return {}
        line = lines[0]
        owners = [window["index"] for window in windows if window["file"] == entrypoint and window["start_line"] <= line <= window["end_line"]]
        if len(owners) != 1:
            return {}
        assignments[owners[0]].append({"alias": alias, "source": entrypoint, "line": line})
    return dict(assignments)


def regional_labels(windows, view, references, *, include_local=False):
    """Assign exact TeX labels and show their explicit uses across regions."""
    from .lean import source_display_tool
    from ..core.tex_proofs import named_proofs

    name = windows[0]["file"]
    raw = inside(view, name).read_text()
    source = source_display_tool().tex_without_comments(raw)
    lines = defaultdict(list)
    for label in re.finditer(r"\\label\s*\{\s*([^{}]+?)\s*\}", source):
        lines[label[1]].append(source.count("\n", 0, label.start()) + 1)

    def owner(line):
        return next((window["index"] for window in windows if window["start_line"] <= line <= window["end_line"]), None)

    hints = defaultdict(dict)
    proofs = named_proofs(view)
    for target, positions in lines.items():
        if len(positions) == 1 and (region := owner(positions[0])) is not None:
            hints[region][target] = {"label": target, "file": name, "line": positions[0], "uses": []}
            if target in proofs:
                hint = hints[region][target]
                (label_file, _, _), proof = proofs[target]
                hint["named_proof"] = proof.location()
                if label_file != name or proof.file != name:
                    continue
                # Line pointers are safe only if neither boundary shares a
                # line with other material. Leave mixed lines to the author.
                first = raw.rfind("\n", 0, proof.start) + 1
                last = raw.find("\n", proof.end)
                if not (raw[first:proof.start].strip() or raw[proof.end:last if last >= 0 else None].strip()):
                    hint["whole_proof_lines"] = True
                hint["proof_occurrences"] = [
                    {"id": r["id"], "target": r["target"], "line": r["source"]["start_line"]}
                    for r in references if r["source"]["file"] == name
                    and proof.start <= r["start_offset"] < r["end_offset"] <= proof.end]
    for ref in references:
        target, location = ref["target"], ref["source"]
        positions = lines.get(target, [])
        if ref["command"].startswith("cite") or location["file"] != name or len(positions) != 1:
            continue
        line = positions[0]
        region, consuming_region = owner(line), owner(location["start_line"])
        if region is None or consuming_region is None or (region == consuming_region and not include_local):
            continue
        hints[region][target]["uses"].append({"id": ref["id"], "region": consuming_region, "source": location})
    return {region: [labels[key] for key in sorted(labels)] for region, labels in hints.items()}


def paragraph_boundaries(lines, start, end):
    """Schedule separated TeX paragraphs without cutting inside a math block."""
    token = re.compile(r"\\(begin|end)\s*\{([\w*]+)\}|\\[A-Za-z@]+|\\.|\$\$?|[{}]")
    match_math = {"$": "$", "$$": "$$", r"\(": r"\)", r"\[": r"\]"}
    environments, result = [], []
    braces, closing, blank = 0, None, False
    for number in range(start, end):
        line = lines[number - 1]
        if environments and environments[-1] in {"verbatim", "verbatim*", "lstlisting", "minted"}:
            if re.fullmatch(r"\s*\\end\s*\{" + re.escape(environments[-1]) + r"\}\s*", line):
                environments.pop()
            blank = False
            continue
        if not line.strip():
            blank = True
            continue
        if blank and braces == 0 and closing is None and environments == ["document"]:
            result.append(number)
        blank = False
        for match in token.finditer(line):
            command, environment = match.groups()
            part = match[0]
            if command == "begin":
                environments.append(environment)
            elif command == "end":
                if not environments or environments.pop() != environment:
                    return []
            elif part == "{":
                braces += 1
            elif part == "}":
                braces -= 1
                if braces < 0:
                    return []
            elif part == closing:
                closing = None
            elif closing is None and part in match_math:
                closing = match_math[part]
    return result if environments == ["document"] and braces == 0 and closing is None else []


def adjacent_proof_starts(lines, start, end):
    """Keep a declared result and its immediately following proof together."""
    theorem_end = re.compile(r"\\end\s*\{(?:theorem|thm|lemma|lem|proposition|prop|corollary|cor|claim)\*?\}\s*$")
    proof_start = re.compile(r"\s*\\begin\s*\{proof\*?\}")
    previous = ""
    protected = set()
    for number in range(start, end):
        current = lines[number - 1]
        if not current.strip():
            continue
        if proof_start.match(current) and theorem_end.search(previous):
            protected.add(number)
        previous = current
    return protected


def document_bounds(lines):
    """The same 1-based [start, end) interval for scheduling and heading hints."""
    start = next((i + 1 for i, line in enumerate(lines) if r"\begin{document}" in line), 1)
    end = next((i + 1 for i, line in enumerate(lines) if re.match(r"\s*\\(?:begin\{thebibliography\}|end\{document\})", line)),
               len(lines) + 1)
    return start, end


# Scheduling heuristics only. None of these thresholds is a limit on nodes,
# local checks, reviews, proof obligations or interpretation of the manuscript.
SINGLE_READER_LOAD = {"characters": 24000, "headings": 8, "environments": 48,
                      "references": 96, "proof_characters": 18000}


def section_load(body):
    """Scheduling hints only. Never promote a lexical match to a mathematical edge."""
    parts = re.split(r"\\section\*?\s*\{", body)
    owners = defaultdict(set)
    uses = []
    for index, part in enumerate(parts):
        for label in re.findall(r"\\label\s*\{([^{}]+)\}",part):
            owners[label.strip()].add(index)
        for ref in re.findall(r"\\(?:[cC]?ref|[cC]?pageref|autoref|eqref)\*?\s*\{([^{}]+)\}",part):
            uses.extend((index,key.strip()) for key in ref.split(","))
    crossings = {(idx,key) for idx,key in uses if len(owners[key])==1 and idx not in owners[key]}
    proofs = re.findall(r"\\begin\s*\{proof\*?\}(.*?)\\end\s*\{proof\*?\}",body,re.S)
    return {"proof_characters":sum(len(" ".join(text.split())) for text in proofs),
            "cross_section_links":len(crossings)}


def inventory_strategy(view, request, source):
    """Plan author ownership once from the frozen edition, before assigning a session.

    A count supplied to auto is a ceiling. Fixed requests, including historical
    request files without a strategy, retain their original choice. Count zero
    is the ordinary, unpartitioned inventory author in both modes.
    """
    from .lean import source_display_tool

    mode = request.get("source_partition_strategy", "fixed")
    count = request["source_partition_count"]
    require(mode in {"auto", "fixed"}, "Unknown source partition strategy.")
    require(digest(source["files"]) == source["sha256"], "Invalid frozen source manifest.")
    base = {"mode": mode, "requested": count, "source_sha256": source["sha256"]}
    if mode == "fixed" or not count:
        return {**base, "selected": count, "reason": "fixed" if mode == "fixed" else "disabled"}
    name = request["entrypoint"]
    if not name.endswith(".tex") or [f for f in source["files"] if f.endswith(".tex")] != [name]:
        return {**base, "selected": 0, "reason": "not-single-tex"}
    path = inside(view, name)
    require(file_sha256(path) == source["files"][name]["sha256"], "Changed frozen TeX source.")
    try:
        lines = source_display_tool().tex_without_comments(path.read_text(encoding="utf-8")).splitlines()
    except UnicodeDecodeError:
        return {**base, "selected": 0, "reason": "no-utf8-outline"}
    start, end = document_bounds(lines)
    body = "\n".join(lines[start-1:end-1])
    load = {**section_load(body), "characters": len(" ".join(body.split())),
            "headings": len(re.findall(r"\\(?:section|subsection|subsubsection)\*?\s*\{", body)),
            "environments": len(re.findall(r"\\begin\s*\{", body)),
            "references": len(re.findall(r"\\(?:[cC]?ref|[cC]?pageref|autoref|eqref|[a-zA-Z]*cite[a-zA-Z]*)\*?\b", body))}
    units = max((load[k] + limit - 1) // limit for k, limit in SINGLE_READER_LOAD.items())
    selected = min(count, units) if units >= 2 else 0
    # Expensive handoffs can dominate a densely cross-referenced paper.
    if selected > 2 and load["cross_section_links"] >= 12 and 2*load["cross_section_links"] >= load["references"]:
        selected -= 1
    reason = "distributed" if selected else "short-single-tex"
    if selected:
        # Avoid a regional wrapper that prevents continuity even though there
        # is no safe place for a second owner in the original TeX.
        selected = len(source_windows(view, name, selected))
        if not selected:
            reason = "no-safe-split"
    return {**base, "selected": selected, "reason": reason,
            "observed": load, "per_author": dict(SINGLE_READER_LOAD)}


def plan_inventory_tasks(tasks, request, view, source):
    """Change only ownership of the author slot. Preserve every independent gate."""
    if request.get("source_partition_strategy") != "auto" or not request.get("source_partition_count"):
        return tasks
    plan = inventory_strategy(view, request, source)
    result = []
    for task in tasks:
        if task.id != "inventory" or task.component != "source.inventory-assembly":
            result.append(task)
            continue
        options = {**task.options, "inventory_strategy": plan}
        component = task.component
        if plan["selected"]:
            options["source_partition_count"] = plan["selected"]
        else:
            component = options.pop("registry_author")
            options.pop("source_partition_count")
            options["whole_paper_author"] = (request.get("author_mode") != "continuous"
                                             and request.get("execution_granularity") == "paper")
        result.append(replace(task, component=component, options=options))
    return result


def prepare_single_registry(task, context, request, view, references):
    """Provide the single author the same shortcuts as regional authors."""
    from .lean import source_display_tool
    from .source_author import USAGE

    strategy = task.options.get("inventory_strategy", {})
    if task.role != "inventory" or context.config.get("rework"):
        return
    name = context.config["entrypoint"]
    selected_single = (strategy.get("reason") in {"short-single-tex", "no-safe-split"}
                       and strategy.get("selected") == 0)
    if not selected_single:
        # A small worker pool may already have selected one author without
        # invoking the regional scheduler. Keep the same drafting aids there.
        if (context.config.get("source_partition_count") != 0 or not context.config.get("fresh_manuscript")
                or context.config.get("scope") != "whole-paper" or not name.endswith(".tex")
                or [f for f in data(context.inputs, "intake")["source_view"] if f.endswith(".tex")] != [name]):
            return
    try:
        text = inside(view, name).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return
    lines = source_display_tool().tex_without_comments(text).splitlines()
    start, end = document_bounds(lines)
    if start >= end:
        return
    section_table = source_sections(view, name, start, end - 1)
    window = {"file": name, "start_line": start, "end_line": end - 1, "index": 1}
    stage_tool(context.work, "source")
    request["source_builder"] = USAGE
    from ..core.tex_proofs import proof_windows
    request["single_registry"] = {"file": name, "sections": section_table,
                                  "proof_windows": proof_windows(lines),
                                  "labels": regional_labels([window], view, references, include_local=True).get(1, [])}
    request["instructions"] += (
        " You own the entire source inventory, including external results. Use source_builder to draft "
        "the complete candidate. The builder seeds sections from single_registry.sections. Check, "
        "correct and supplement these heading hints using the source. Inspect single_registry.labels "
        "for exact label uses, especially named_proof in a different section. Give the result its full "
        "printed proof span and assign both sections. Keep distinct mathematical uses as separate edges. "
        "Resolve every dependency_cycles witness at the indicated premise or step against the actual text. "
        "Report genuine circularity. Leave independent judgments to the reviewers.")


def source_windows(view, entrypoint, parallelism, references=()):
    from .lean import source_display_tool

    if not entrypoint.endswith(".tex"):
        return []
    text = inside(view, entrypoint).read_text()
    lines = source_display_tool().tex_without_comments(text).splitlines()
    start, end = document_bounds(lines)
    if end <= start:
        return []
    headings = [i for i in range(start + 1, end)
                if re.match(r"\s*\\(?:section\*?\{|appendix\b)", lines[i - 1])]
    # Keep the abstract with the introduction and the appendix marker with its section.
    split = [line for previous, line in zip(headings, headings[1:]) if not
             (line == previous + 1 and lines[previous - 1].lstrip().startswith(r"\appendix"))]
    heading_splits = set(split)
    # Extra authors can work within longer sections. Exact record ownership
    # and section identifiers still come from the frozen manuscript.
    expanded = False
    if headings and parallelism > len(split) + 1:
        protected = adjacent_proof_starts(lines, start, end)
        paragraphs = {line for line in paragraph_boundaries(lines, start, end)
                      if line > headings[0] and line not in headings and line not in protected
                      and not lines[line - 1].lstrip().startswith(r"\end{")}
        if paragraphs:
            split = sorted(heading_splits | paragraphs)
            expanded = True
    groups = min(parallelism, len(split) + 1)
    if groups < 2:
        return []
    weight_at = dict.fromkeys(range(start, end + 1), 0)
    if expanded:
        counts = defaultdict(int)
        bibliography = set()
        for ref in references:
            location = ref["source"]
            if location["file"] == entrypoint and start <= location["start_line"] < end:
                counts[location["start_line"]] += 4
                if ref["command"].startswith("cite"):
                    bibliography.add(ref["target"])
        weight_at[start] = 4 * len(bibliography)
        for number in range(start, end):
            line = lines[number - 1].strip()
            weight_at[number + 1] = weight_at[number] + (1 + len(line) // 72 if line else 0) + counts[number]
    else:
        weight_at = {line: line - start for line in range(start, end + 1)}
    bounds = [start]
    for group in range(1, groups):
        ideal = weight_at[end] * group / groups
        later = [line for line in split if line > bounds[-1]]
        remaining = groups - group - 1
        choices = later[:len(later) - remaining]
        bounds.append(min(choices, key=lambda line: (abs(weight_at[line] - ideal), line not in heading_splits, line)))
    bounds.append(end)
    return [{"file": entrypoint, "start_line": a, "end_line": b - 1} for a, b in zip(bounds, bounds[1:])]


def regional_schedule(view, name, windows, references):
    """Estimate reading load only. This cannot alter region or claim ownership."""
    from .lean import source_display_tool
    text = inside(view, name).read_text(encoding="utf-8")
    lines = source_display_tool().tex_without_comments(text).splitlines()
    counts = Counter(ref["source"]["start_line"] for ref in references if ref["source"]["file"] == name)
    bibliography = {ref["target"] for ref in references if ref["command"].startswith("cite")}
    def cost(w):
        weight = 4 * len(bibliography) if w["index"] == 1 else 0
        for i in range(w["start_line"], w["end_line"] + 1):
            line = lines[i-1].strip()
            weight += (1 + len(line) // 72 if line else 0) + 4 * counts[i]
        return weight
    return sorted(({"index": w["index"], "weight": cost(w)} for w in windows),
                  key=lambda row: (-row["weight"], row["index"]))


def source_sections(view, name, start, end):
    from .lean import source_display_tool

    raw = inside(view, name).read_text(encoding="utf-8")
    lines = raw.splitlines()
    clean = source_display_tool().tex_without_comments(raw).splitlines()
    scope = []
    appendix = False
    for line in range(start, end + 1):
        heading = clean[line - 1].lstrip()
        if heading.startswith(r"\appendix"):
            appendix = True
        match = re.match(r"\\(section|subsection|subsubsection)\*?\{([^{}]+)\}", heading)
        if line == start:
            loc, title, level = lines[line - 1], "Front matter", "document"
        elif match:
            loc, title = match[0], match[2]
            level = "appendix" if appendix and match[1] == "section" else "section" if match[1] == "section" else "subsection"
        else:
            continue
        if not loc.strip():
            continue
        span = {"file": name, "start_line": line, "end_line": line, "excerpt": loc}
        source_span(span, view)
        scope.append({"id": f"section:{line}", "ordinal": len(scope) + 1, "title": title,
                      "level": level, "source": span})
    return scope


def check_region(window, draft, source):
    require(not draft["sections"], "Use the source section table supplied by the program.")
    owner = unique(draft["nodes"])
    for row in owner.values():
        span = row["source"]
        source_span(span, source)
        require(span["file"] == window["file"] and window["start_line"] <= span["start_line"] <= window["end_line"],
                "An original item left its assigned statement region: " + row["id"])
    for field in ("premises", "references", "citation_uses"):
        require(all(row["node"] in owner for row in draft[field]), "A record in " + field + " belongs to a different author.")
    require(window["index"] == 1 or not draft["external_results"], "The first author owns the shared bibliography registry.")


def missing_claim_records(draft):
    return [{"node": row["id"], "source": row["source"]} for row in draft["nodes"] if not row["clauses"]]


def cycle_witnesses(candidate):
    """Show each role and consuming step, without proposing which edge to remove."""
    nodes = unique(candidate["nodes"])
    premises = defaultdict(set)
    for p in candidate["premises"]:
        premises[p["node"], p["id"]].update(p["dependencies"])
    for path in dependency_cycles(nodes, local_only=True):
        edges = []
        for consumer, target in zip(path, path[1:]):
            item = nodes[consumer]
            roles = [k for k in ("statement", "proof", "context") if target in item[k+"_dependencies"]]
            uses = [{"step":s["id"],"premise":p} for s in item["proof_steps"]
                    for p in s["premises"] if target in premises[consumer,p]]
            edges.append({"consumer":consumer,"target":target,"roles":roles,"uses":uses})
        yield {"path":path,"edges":edges}


def routing_advice(draft):
    """Surface identifier mixups before waiting for the other source regions.

    Peers may supply missing records. These are advisory, never evidence of
    a dependency, missing proof or mathematical resolution.
    """
    premises = {row["id"] for row in draft["premises"]}
    applications = {row["id"] for row in draft["citation_uses"]}
    external = {row["external"] for row in draft["citation_uses"]}
    local = {row["id"] for row in draft["nodes"]}
    nonlocal_ids = external - local
    misplaced = premises - applications
    refs = [{"node":row["node"], "line":row["source"]["start_line"], "target":row["target"],
             "premise":row["use"]} for row in draft["references"]
            if row["use"] in misplaced and not row["command"].startswith("cite")]
    issues = {}
    if refs:
        issues["premises_in_citation_slot"] = refs
    groups = {}
    for row in draft["premises"]:
        for token in nonlocal_ids.intersection(row["dependencies"]):
            groups.setdefault((row["node"],token), {"premises":[], "checks":[]})["premises"].append(row["id"])
    for node in draft["nodes"]:
        for check in node["required_checks"]:
            for token in nonlocal_ids.intersection(check["allowed_dependencies"]):
                groups.setdefault((node["id"],token), {"premises":[], "checks":[]})["checks"].append(check["id"])
    if groups:
        issues["external_ids_in_node_fields"] = [
            {"node":owner, "external":token, **groups[owner,token]} for owner,token in sorted(groups)]
    return issues


def regional_problems(draft, sections, view, references):
    from ..core.source import reference_coverage
    from ..core.tex_proofs import named_proof_gaps
    from .source import derive_clause_checks, derive_proof_edges

    problems = {}
    if missing := missing_claim_records(draft):
        problems["missing_claims"] = missing
    incomplete = {row["node"] for row in problems.get("missing_claims", [])}
    candidate = deepcopy(draft)
    if fragments := named_proof_gaps(candidate, view):
        problems["incomplete_named_proofs"] = fragments
    try:
        derive_clause_checks(candidate)
    except ContractError as error:
        problems["clause_diagnostics"] = [{"error": str(error)}]
    invalid = []
    by_owner = {(p["node"],p["id"]):p for p in candidate["premises"]}
    for row in candidate["nodes"]:
        try:
            validate_inventory_node_fields(row, sections, view)
            if row["id"] not in incomplete:
                validate_inventory_node_obligations(row, view)
                from ..core.dependency_roles import validate_roles
                validate_roles(row)
                if any("input_uses" in s for s in row["proof_steps"]):
                    validate_input_uses(row, {pid:p for (owner,pid),p in by_owner.items() if owner == row["id"]})
        except (ContractError, FileNotFoundError) as error:
            invalid.append({"node": row["id"], "source": row["source"], "error": str(error)})
    if invalid:
        problems["invalid_item_fields"] = invalid
    if len({n["id"] for n in candidate["nodes"]}) == len(candidate["nodes"]):
        # Premise names shared across regions are qualified at assembly.
        if len({p["id"] for p in candidate["premises"]}) == len(candidate["premises"]):
            derive_proof_edges(candidate)
        if cycles := list(cycle_witnesses(candidate)):
            problems["dependency_cycles"] = cycles
    try:
        if gaps := reference_coverage(candidate, view, references):
            problems["reference_gaps"] = gaps
    except (ContractError, FileNotFoundError) as error:
        problems["reference_diagnostics"] = [{"error": str(error)}]
    return problems


def region_workspace(root, number, file):
    base = root / f"register-{number:02}"
    for suffix in ("-repair", "-claims"):
        folder = base.with_name(base.name + suffix)
        if (folder / file).is_file():
            return folder
    return base


def unbound_citation_regions(drafts):
    """Give unregistered citation premise IDs to the region that authored the use."""
    owners = {row["id"]: window["index"] for window, draft in drafts for row in draft["nodes"]}
    uses = chain.from_iterable(draft["citation_uses"] for _, draft in drafts)
    premises = chain.from_iterable(draft["premises"] for _, draft in drafts)
    affected = defaultdict(list)
    for row in citation_context_gaps(uses, premises):
        affected[owners[row["node"]]].append(row)
    return dict(affected)


def joined_registry_problems(candidate, drafts, view, references):
    """Locate independently repairable errors that require the complete registry."""
    from ..core.source import verify_references
    from ..core.source_locators import normalize
    from .source import derive_registry, inventory_problems

    proposed = deepcopy(candidate)
    normalize(proposed, view)
    derive_registry(proposed, view, references)
    derive_reference_edges(proposed, view, references)
    reference_problems = []
    verify_references(proposed, view, references, problems=reference_problems)
    owners = {row["id"]: window["index"] for window, draft in drafts for row in draft["nodes"]}
    assigned = {}
    for cycle in cycle_witnesses(proposed):
        regions = {owners[nid] for nid in cycle["path"]}
        if len(regions) == 1:
            assigned.setdefault(next(iter(regions)), {}).setdefault("dependency_cycles", []).append(cycle)
        # A mixed cycle still needs one reconciliation over all participants.
    for field, rows in (("joined_item_problems", inventory_problems(proposed, view)),
                        ("joined_reference_problems", reference_problems)):
        for row in rows:
            if row.get("node") in owners:
                assigned.setdefault(owners[row["node"]], {}).setdefault(field, []).append(row)
    return assigned


def joined_reference_context(candidate, view, references, issues):
    """Show the registrations for the exact offending occurrences across region boundaries."""
    from ..core.source import reference_occurrences

    wanted = {issue["id"] for issue in issues}
    selected = [ref for ref in references if ref["id"] in wanted]
    uses = {use["id"]: use for use in candidate["citation_uses"]}
    evidence = defaultdict(list)
    for nid, node, occurrence, rows in reference_occurrences(candidate, view, selected):
        for row in rows:
            use = uses.get(row["use"])
            step_ids = {row.get("local_step"), use["step"] if use and use["node"] == nid else None}
            steps = [{"id": step["id"], "source": step["source"]} for step in node["proof_steps"] if step["id"] in step_ids]
            evidence[occurrence["id"]].append({"node": nid, "registration": row, "citation_use": use, "step_sources": steps})
    return dict(evidence)


def regional_census_preview(store, intake_binding, window, draft, *, view=None):
    """Use a completed blind census of this edition as nonblocking author advice."""
    from .source import census_preview, derive_clause_checks

    inputs = store.completed(only={"independent_inventory"})
    census = inputs.get("independent_inventory")
    if not census:
        return None
    member = "controller-context.json"
    recorded = census["manifest"]["files"].get(member)
    if not recorded:
        return None
    context = inside(Path(census["artifact"]), member)
    if (file_sha256(context) != recorded["sha256"]
            or load_json(context)["inputs"].get("intake") != intake_binding):
        return None
    original = data(inputs, "independent_inventory")
    assigned = [row for row in original["nodes"] if row["source"]["file"] == window["file"]
                and window["start_line"] <= row["source"]["start_line"] <= window["end_line"]]
    candidate = deepcopy(draft)
    derive_clause_checks(candidate)
    return {"attempt": census["attempt"], "manifest_sha256": census["manifest"]["sha256"],
            **census_preview(candidate, {**original, "nodes": assigned}, view=view)}


def assemble(drafts, sections, source, *, premise_renames=None):
    """Join actual author records. Cross-section locators must be unique."""
    for window, draft in drafts:
        check_region(window, draft, source)
    candidate = {key: [deepcopy(row) for _, draft in drafts for row in draft[key]] for key in SCHEMAS["inventory"]["properties"]}
    candidate["sections"] = deepcopy(sections)
    nodes = unique(candidate["nodes"])
    anchors = defaultdict(set)
    for row in nodes.values():
        if row["tex_label"]:
            anchors["label:" + row["tex_label"]].add(row["id"])
        anchors["line:" + str(row["source"]["start_line"])].add(row["id"])
    unresolved = {}

    def resolve(token):
        if token is None or token in nodes or not token.startswith(("label:", "line:")):
            return token
        values = anchors[token]
        if len(values) != 1:
            unresolved[token] = sorted(values)
            return token
        return next(iter(values))

    def resolve_fields(row, fields):
        for key in fields:
            row[key] = list(dict.fromkeys(map(resolve, row[key])))

    for row in candidate["nodes"]:
        resolve_fields(row, ("statement_dependencies", "proof_dependencies", "context_dependencies"))
        row["parent_item"] = resolve(row["parent_item"])
        for clause in row["clauses"]:
            if "type_inputs" in clause:
                resolve_fields(clause, ("type_inputs",))
            if "roles" in clause:
                resolve_fields(clause["roles"], ("definition","background","check_only"))
                for via in clause["roles"]["via"]:
                    for field in ("provider","target"):
                        via[field] = resolve(via[field])
        for step in row["proof_steps"]:
            for use in step.get("input_uses", []):
                resolve_fields(use, ("direct","through"))
        for goal in row["required_checks"]:
            resolve_fields(goal, ("allowed_dependencies",))
    for row in candidate["premises"]:
        resolve_fields(row, ("dependencies",))
        for support in row.get("supporting_sources", []):
            if producer := support.get("producer"):
                producer["node"] = resolve(producer["node"])
    for row in candidate["references"]:
        row["resolved_node"] = resolve(row["resolved_node"])
        if "label_owner" in row:
            row["label_owner"] = resolve(row["label_owner"])
    for field in ("contributions", "materials", "scope_resolution"):
        for row in candidate[field]:
            resolve_fields(row, ("nodes",))
    for row in candidate["problems"]:
        for part in row["parts"]:
            resolve_fields(part, ("nodes",))
    if unresolved:
        raise UnresolvedSourceAliases(unresolved)
    candidate["nodes"].sort(key=lambda row: (row["source"]["file"], row["source"]["start_line"], row["ordinal"], row["id"]))
    for ordinal, row in enumerate(candidate["nodes"], 1):
        row["ordinal"] = ordinal
    renames = qualify_premise_names(candidate)
    if premise_renames is not None:
        premise_renames[:] = renames
    return candidate


def preview_region(run, attempt, number, filename):
    """Check the current region and show the program's join diagnostics when available."""
    from ..core import source_transport
    from ..core.source import reference_coverage
    from ..core.source_locators import normalize
    from ..core.store import Store
    from .source import InventoryChecks, apply_scope_assignment, derive_clause_checks, derive_registry, inventory_pdf_anchors

    root = inside(run / "work", attempt)
    assignment = load_json(root / "controller-context.json")
    store = Store(run)
    require(assignment["task"]["id"] == "inventory" and store.attempt_current("inventory", attempt, respect_control=True),
            "The regional source assignment is no longer active.")
    plan = load_json(root / "inventory-assembly-plan.json")
    window = next((item for item in plan["windows"] if item["index"] == number), None)
    require(window is not None, "Select an assigned source region.")
    work = inside(root, region_workspace(root, number, "request.json").name)
    request = load_json(work / "request.json")
    require(request.get("inventory_region") == window, "The regional source assignment changed.")
    bound = assignment["inputs"]["intake"]
    intake = store.committed_attempt(bound["attempt"])
    require(intake and intake["manifest"]["sha256"] == bound["manifest_sha256"], "The frozen source intake changed.")
    inputs = {"intake": intake}
    original = data(inputs, "intake")
    view = payload_path(inputs, "intake", original["view"])
    config = load_json(run / "request.json")
    files = [row["source"] for row in load_json(work / "source-index.json")["files"]]
    require(set(files) <= original["source_view"].keys(), "The regional source index left the frozen edition.")
    references = original["cross_reference_candidates"]
    pointers = source_transport.SourcePointers(view, files, references)
    transport = source_transport.schema(SCHEMAS["inventory"], targets=config["targets"], compact_references=bool(references))
    from .source_arguments import FILE as argument_file
    require(inside(work,filename) != (work/argument_file).resolve(), "Keep the generated index separate from the draft.")
    local = source_transport.decode(read_json_at(work, filename), transport, pointers, config["targets"])
    validate(local, SCHEMAS["inventory"])
    from ..core.dependency_roles import preflight_roles
    if problems := preflight_roles(local,request,regional=True):
        return problems
    corrections = normalize(local, view)
    scope_assignments = apply_scope_assignment(local, config)
    check_region(window, local, view)

    drafts, waiting = [(window, local)], []
    for other in plan["windows"]:
        if other["index"] == number:
            continue
        sibling = region_workspace(root, other["index"], "checked-shape-candidate.json") / "checked-shape-candidate.json"
        if sibling.is_file():
            candidate = read_json_at(root, sibling.relative_to(root).as_posix())
            validate(candidate, SCHEMAS["inventory"])
            drafts.append((other, candidate))
        else:
            waiting.append(other["index"])
    report = {"ok": True, "publication": False, "region": number, "local_items": len(local["nodes"]),
              "normalized_locators": len(corrections), "waiting_for_regions": waiting, "join_ok": None}
    if scope_assignments:
        report["scope_assignments"] = scope_assignments
    if advice := routing_advice(local):
        report["routing_advice"] = advice
    section_ids = {item["id"] for item in plan["sections"]}
    if problems := regional_problems(local, section_ids, view, references):
        return {**report, "ok": False, "error": "This region has incomplete or invalid source-item records.",
                **problems, **failed_draft_notes(local, view, references, problems.get("incomplete_named_proofs"))}
    report["shared_proof_passages"] = list(passage_review_rows({"proof_passages": proof_passages(local, view)}).values())
    if original.get("pdfs"):
        from .source import pdf_reading_queue
        local_pdf = inventory_pdf_anchors(local, inputs)
        if queue := pdf_reading_queue(local, local_pdf):
            report["pdf_reading_queue"] = queue
        from .source_questions import incomplete_ranges
        if incomplete := incomplete_ranges(local, local_pdf["bindings"]):
            report["incomplete_pdf_ranges"] = incomplete
    # Keep this live while peers and the blind census are still writing.
    # A peer's shape file is a draft; its contents are advice only.
    derived = deepcopy(local)
    derived_rows = derive_clause_checks(derived)
    from .source_arguments import publish
    report["argument_index"] = publish(work, derived, view, regional=True)
    report["first_pass"] = preflight_notes(derived, view)
    if inherited := [[r["node"], r["clause"]] for r in derived_rows if r["check"]["allowed_dependencies"]]:
        report["first_pass"]["inherited_clause_permissions"] = inherited
    if len(drafts) > 1:
        available = {"nodes": [n for _, draft in drafts for n in draft["nodes"]]}
        try:
            report["first_pass"]["reverse_use_hints"] = edge_hints(
                available, view, targets={n["id"] for n in local["nodes"]})
        except (ContractError, OSError):
            pass  # Peers can still have unresolved source locations.
    if advice := regional_census_preview(store, bound, window, local, view=view):
        report["independent_census_preview"] = advice
    if waiting:
        if gaps := citation_context_gaps(local["citation_uses"], local["premises"]):
            report["unbound_local_citation_context"] = gaps
        return report
    other_problems = {window["index"]: problems for window, draft in drafts
                      if window["index"] != number and (problems := regional_problems(draft, section_ids, view, references))}
    if other_problems:
        return {**report, "join_ok": False, "problems_in_other_regions": other_problems,
                "reason": "Submit the locally valid candidate. The controller will route each problem to its author."}
    joined = None
    try:
        joined = assemble(sorted(drafts, key=lambda pair: pair[0]["index"]), plan["sections"], view)
        if gaps := unbound_citation_regions(drafts):
            return {**report, "ok": number not in gaps, "join_ok": False, "unbound_citation_context_by_region": gaps}
        if field_errors := joined_registry_problems(joined, drafts, view, references):
            return {**report, "ok": number not in field_errors, "join_ok": False, "joined_registry_problems_by_region": field_errors}
        normalize(joined, view)
        derive_registry(joined, view, references)
        report["derived_reference_edges"] = derive_reference_edges(joined, view, references)
        pdf = inventory_pdf_anchors(joined, inputs, update=True)
        if pdf["corrections"]:
            report["pdf_location_corrections"] = pdf["corrections"]
        checks = {**inputs, "inventory": {"result": {"data": joined}}}
        InventoryChecks().execute(None, Context(run, work, attempt, config, checks, lambda: False, lambda *_: None))
    except ContractError as error:
        report.update(ok=False, join_ok=False, error=str(error))
        if isinstance(error, AmbiguousPremiseNames):
            issues = error.by_region(drafts)
            report.update(ok=number not in issues, ambiguous_premises_by_region=issues)
        if isinstance(error, UnresolvedSourceAliases):
            report["aliases_by_original_region"] = exact_alias_regions(error.aliases, plan["windows"], view)
        if joined:
            report["reference_gaps"] = reference_coverage(joined, view, original["cross_reference_candidates"])
        return report
    return {**report, "join_ok": True, "joined_items": len(joined["nodes"])}


class InventoryAssembly(AgentComponent):
    info = ComponentInfo("source.inventory-assembly", "11", ("agent",))

    def execute(self, task, context):
        from .source import (REGISTRY_CHANGES, InventoryChecks, apply_scope_assignment, derive_registry,
                             inventory_problems, publish_pdf_corrections)
        from ..core.source import reference_coverage
        from ..core.source_locators import normalize

        intake = data(context.inputs, "intake")
        view = payload_path(context.inputs, "intake", intake["view"])
        name = context.config["entrypoint"]
        author = task.options["registry_author"]
        agent = self.agent_for(task, "registry_author")
        task = replace(task, component=author)
        if context.config.get("rework") or agent.info.synthetic or len([name for name in intake["source_view"] if name.endswith(".tex")]) != 1:
            return agent.execute(task, context)
        windows = source_windows(view, name, task.options["source_partition_count"], intake["cross_reference_candidates"])
        if len(windows) < 2:
            return agent.execute(task, context)
        sections = source_sections(view, name, windows[0]["start_line"], windows[-1]["end_line"])
        section_ids = {section["id"] for section in sections}
        references = intake["cross_reference_candidates"]
        windows = [{**window, "index": index, "total": len(windows)} for index, window in enumerate(windows, 1)]
        schedule = regional_schedule(view, name, windows, references)
        ranks = {row["index"]: rank for rank, row in enumerate(schedule)}
        author_plan = {"sections": sections, "windows": windows, "launch_order": schedule,
                       "notation_index": notation_index(view, [name]),
                       "regional_labels": regional_labels(windows, view, intake["cross_reference_candidates"])}
        write_json(context.work / "inventory-assembly-plan.json", author_plan)

        def run(window, cancelled, repair=None, suffix=""):
            region = f"register-{window['index']:02}"
            work = context.work / (region + suffix)
            work.mkdir()
            options = {**task.options, "source_partition": window}
            if repair:
                previous = region_workspace(context.work, window["index"], "checked-shape-candidate.json")
                options["source_region_repair"] = {"previous_candidate": str(previous / "checked-shape-candidate.json"),
                                                   **repair}
            try:
                child = replace(task, role="inventory_partition", options=options)
                result = agent.execute(child, replace(context, work=work, cancelled=cancelled))
                result.validate()
                require(result.outcome == "complete" and result.session_id and not result.origin and not result.synthetic,
                        "No complete fresh source author candidate for this region.")
                validate(result.data, SCHEMAS["inventory"])
                if corrections := normalize(result.data, view):
                    write_json(work / "source-locator-normalization.json", corrections)
                if assignments := apply_scope_assignment(result.data, context.config):
                    write_json(work / "whole-paper-scope-assignment.json", assignments)
                write_json(work / "checked-shape-candidate.json", result.data)
                return result, None, result.usage
            except (ValueError, OSError) as error:
                usage = observed_usage(work).get("usage", {})
                return None, str(error), usage

        def initial(window, cancelled):
            with regional_launch(ranks[window["index"]], len(windows)):
                result, error, usage = run(window, cancelled)
            if not result:
                return (result, error, usage), {}
            problems = regional_problems(result.data, section_ids, view, references)
            if not problems or cancelled():
                return (result, error, usage), problems
            context.emit("inventory_region_preflight_rework",
                         {"region": window["index"], "problems": {key: len(rows) for key, rows in problems.items()}})
            preview = failed_draft_notes(result.data, view, references, problems.get("incomplete_named_proofs"))
            corrected, problem, extra = run(window, cancelled, {**problems, **preview}, "-claims")
            total = combined_usage([value for value in (usage, extra) if value])
            if not corrected:
                context.emit("inventory_region_preflight_rework_failed", {"region": window["index"], "error": problem})
                return (result, None, total), problems
            require(corrected.session_id != result.session_id, "An early source repair needs a fresh observed author.")
            remaining = regional_problems(corrected.data, section_ids, view, references)
            return (replace(corrected, additional_sessions=[result.session_id], usage=total), None, total), remaining

        outcomes = run_independent(tuple(lambda cancelled, window=window: initial(window, cancelled) for window in windows), context.cancelled)
        parts = [part for part, _ in outcomes]
        prepared = [(window, result.data) for window, (result, _, _) in zip(windows, parts, strict=True) if result]
        sessions = [session for result, _, _ in parts if result for session in [result.session_id, *result.additional_sessions]]
        require(len(sessions) == len(set(sessions)), "The independent author regions shared a session.")
        usages = [usage for _, _, usage in parts if usage]
        failures = [{"index": window["index"], "error": error} for window, (_, error, _) in zip(windows, parts, strict=True) if error]
        candidate = None
        premise_renames = []
        repaired_regions = set()
        repairs = {window["index"]: problems for window, (_, problems) in zip(windows, outcomes, strict=True) if problems}
        if not failures:
            try:
                candidate = assemble(prepared, sections, view, premise_renames=premise_renames)
                for region, issues in joined_registry_problems(candidate, prepared, view, references).items():
                    if rows := issues.get("joined_reference_problems"):
                        issues["read_only_reference_context"] = joined_reference_context(candidate, view, references, rows)
                    repairs.setdefault(region, {}).update(issues)
            except AmbiguousPremiseNames as error:
                for region, groups in error.by_region(prepared).items():
                    repairs.setdefault(region, {})["ambiguous_premise_names"] = groups
            except UnresolvedSourceAliases as error:
                assignments = exact_alias_regions(error.aliases, windows, view)
                if not assignments:
                    failures.append({"index": None, "error": str(error)})
                else:
                    for region, aliases in assignments.items():
                        repairs.setdefault(region, {})["aliases"] = aliases
            except ContractError as error:
                failures.append({"index": None, "error": str(error)})
        if not failures:
            for region, gaps in unbound_citation_regions(prepared).items():
                repairs.setdefault(region, {})["unbound_citation_context"] = gaps
        if repairs and not failures:
            candidate = None
            affected = [window for window in windows if window["index"] in repairs]
            write_json(context.work / "inventory-region-repairs.json", {"regions": repairs})
            attempts = run_independent(tuple(lambda cancelled, window=window: run(window, cancelled, repairs[window["index"]], "-repair")
                                             for window in affected), context.cancelled)
            by_region = {window["index"]: draft for window, draft in prepared}
            for window, (result, problem, usage) in zip(affected, attempts, strict=True):
                if usage:
                    usages.append(usage)
                if result is None:
                    failures.append({"index": window["index"], "error": problem})
                    continue
                require(result.session_id not in sessions, "A source-region repair needs a fresh observed author.")
                sessions.append(result.session_id)
                by_region[window["index"]] = result.data
                repaired_regions.add(window["index"])
            prepared = [(window, by_region[window["index"]]) for window in windows]
            context.emit("inventory_regions_repaired", {"requested": sorted(repairs), "submitted": sorted(repaired_regions)})
        if not failures:
            try:
                if candidate is None:
                    candidate = assemble(prepared, sections, view, premise_renames=premise_renames)
                if premise_renames:
                    write_json(context.work / "qualified-premise-names.json",
                               {"phase": "assembled-before-normalization", "registry_sha256": digest(candidate),
                                "renames": premise_renames})
                corrections = normalize(candidate, view)
                changes = derive_registry(candidate, view, references)
                projected = derive_reference_edges(candidate, view, references)
                artifacts = {"source-locator-normalization.json": corrections,
                             **{REGISTRY_CHANGES[key][0]: rows for key, rows in changes.items()},
                             "derived-reference-edges.json": projected}
                for name, rows in artifacts.items():
                    if rows:
                        write_json(context.work / name, rows)
                if clauses := changes["derived_clause_checks"]:
                    context.emit("source_clause_checks_derived", {"checks": len(clauses)})
                publish_pdf_corrections(candidate, context)
                ephemeral = {**context.inputs, "inventory": {"result": {"data": candidate}}}
                InventoryChecks().execute(task, replace(context, inputs=ephemeral))
                notes = preflight_notes(candidate, view)
                write_json(context.work / "source-first-pass.json", notes)
                context.emit("inventory_first_pass", {"advisory_items": len(notes["item_hints"]),
                             "reverse_uses": len(notes["reverse_use_hints"]), "projected_edges": len(projected)})
            except ContractError as error:
                failures.append({"index": None, "error": str(error)})
                if candidate:
                    failures[-1]["item_problems"] = inventory_problems(candidate, view)
                    failures[-1]["reference_gaps"] = reference_coverage(candidate, view, intake["cross_reference_candidates"])
        context.emit("inventory_regions_joined", {"assigned": len(windows), "received": len(prepared), "fallback": bool(failures)})
        if failures:
            from .inventory_delta import assembly_binding
            binding = assembly_binding(candidate)
            recovery = {"plan": author_plan, "failures": failures, "combined_candidate": candidate,
                        "draft_sha256": binding, "approval": False,
                        "dependency_cycles": list(cycle_witnesses(candidate)) if binding else [],
                        "drafts": [region_workspace(context.work, window["index"], "checked-shape-candidate.json").name
                                   + "/checked-shape-candidate.json" for window, _ in prepared]}
            write_json(context.work / "inventory-assembly-recovery.json", recovery)
            result = agent.execute(replace(task, options={**task.options, "inventory_assembly_recovery": True,
                                                         "assembly_draft_sha256": binding}), context)
            require(load_json(context.work / "inventory-assembly-recovery.json") == recovery,
                    "The original regional drafts or assembly diagnostics changed during reconciliation.")
            if binding and result.outcome == "complete":
                from .inventory_delta import check_proof_tail
                check_proof_tail(result.data, candidate, view)
            require(result.session_id and result.session_id not in sessions, "The reconciliation author needs a new observed session.")
            usages.append(result.usage)
            return replace(result, additional_sessions=sessions, usage=combined_usage(usages))
        return Result(candidate, session_id=sessions[0], additional_sessions=sessions[1:], usage=combined_usage(usages))


def combined_usage(usages):
    names = set().union(*(set(value) for value in usages))
    return {name: sum(row[name] for row in usages) for name in names if all(type(row.get(name)) is int for row in usages)}


