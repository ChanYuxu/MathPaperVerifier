"""Validate the frozen Verifier registry and compare structural proof references."""
from collections import defaultdict, deque
from pathlib import Path
import re
import subprocess

from lean_environment_audit import sha
from source_display import lean_declarations, tex_without_comments
from verification_impact import NON_PROOF, fingerprint, names, source_graph_diagnostics
from verification_task import TASK_FILE, read_task

SCHEMA = "pmr-verifier-source/1"
AXIOMS = {"propext", "Classical.choice", "Quot.sound"}
REFERENCE = re.compile(
    r"\\(eqref|[cC]ref|[aA]utoref|pageref|ref|(?:[a-zA-Z]*cite[a-zA-Z]*))"
    r"\*?(?:\s*\[[^\[\]]*\]){0,2}\s*\{([^{}]+)\}"
)


def enabled(state, report):
    rules = state.get("rules", {}).get("files", {})
    return ("verification_evidence.py" in rules or TASK_FILE in rules or "source_registry" in report)


def need(condition, message):
    if not condition:
        raise ValueError(message)


def dictionary(value, label):
    need(isinstance(value, dict) and all(isinstance(key, str) and key.strip() for key in value),
         f"{label} must be a keyed object.")
    return value


def text(value, label):
    need(isinstance(value, str) and value.strip(), f"{label} is required.")
    return value


def array(value, label):
    need(isinstance(value, list), f"{label} must be an array.")
    return value


class FrozenSources:
    """Read source selections by file and snapshot, with an exact UTF-8 excerpt hash."""

    def __init__(self, run, state, *, pdf_cache=None):
        self.run, self.state = run, state
        self.files, self.regions = {}, defaultdict(set)
        self.pdf = {} if pdf_cache is None else pdf_cache

    def file(self, filename, artifact=None):
        if artifact is not None:
            text(artifact, "Source artifact ID")
        record = self.state["input"] if artifact is None else self.state["artifacts"].get(artifact)
        frozen = record and record["files"].get(filename)
        need(frozen, "Source file is outside the frozen snapshot.")
        key = (artifact, filename)
        relative = (record["path"] if artifact else "input") + "/" + filename
        path = (self.run / relative).resolve()
        path.relative_to(self.run.resolve())
        if key not in self.files:
            raw = path.read_bytes()
            need(sha(raw) == frozen["sha256"], "Frozen source bytes changed.")
            self.files[key] = raw
        return self.files[key], relative, frozen["sha256"]

    def selection(self, row, *, project=None):
        filename = text(row.get("file"), "Source file")
        artifact = row.get("artifact")
        if project is not None:
            need(artifact in (None, project), "Lean excerpt is outside the audited project.")
            artifact = project
        raw, relative, file_sha = self.file(filename, artifact)
        if "file_sha256" in row:
            need(file_sha == row["file_sha256"], "Source file/version binding does not match.")
        selector = {"file": filename, "file_sha256": file_sha}
        if artifact is not None:
            selector["artifact"] = artifact
        if Path(filename).suffix.lower() == ".pdf":
            page, box = row.get("page"), row.get("box")
            need(type(page) is int and page > 0 and isinstance(box, list) and len(box) == 4
                 and all(type(v) is int and v >= 0 for v in box) and min(box[2:]) > 0,
                 "PDF spans require a page and an integer crop box in points.")
            geometry = (file_sha, page)
            if geometry not in self.pdf:
                size = subprocess.run(
                    ["pdfinfo", "-f", str(page), "-l", str(page), "-"],
                    input=raw, capture_output=True, check=True, timeout=15).stdout.decode("utf-8", errors="replace")
                match = re.search(r"Page\s+(?:\d+\s+)?size:\s*([\d.]+)\s+x\s+([\d.]+) pts", size)
                need(match, "PDF physical page is unavailable.")
                width, height = map(float, match.groups())
                rotation = re.search(r"Page\s+(?:\d+\s+)?rot:\s*(-?\d+)", size)
                if rotation and int(rotation[1]) % 180:
                    width, height = height, width
                self.pdf[geometry] = (width, height)
            width, height = self.pdf[geometry]
            need(box[0] + box[2] <= width and box[1] + box[3] <= height,
                 "PDF source box is outside its recorded page.")
            projection = (file_sha, page, *box)
            if projection not in self.pdf:
                x, y, w, h = map(str, box)
                self.pdf[projection] = subprocess.run(
                    ["pdftotext", "-f", str(page), "-l", str(page), "-r", "72", "-x", x, "-y", y,
                     "-W", w, "-H", h, "-enc", "UTF-8", "-layout", "-", "-"],
                    input=raw, capture_output=True, check=True, timeout=15).stdout
            raw = self.pdf[projection]
            selector.update(page=page, box=box)
        return raw, selector, relative

    @staticmethod
    def excerpt(raw, start, end):
        need(type(start) is int and type(end) is int and 0 <= start < end <= len(raw),
             "Source byte range is invalid.")
        selected = raw[start:end]
        return sha(selected), text(selected.decode("utf-8"), "Source excerpt")

    def span(self, value, *, project=None):
        row = dictionary(value, "Source span")
        need("file_sha256" in row, "Source file/version binding does not match.")
        raw, selector, relative = self.selection(row, project=project)
        start, end = row.get("start"), row.get("end")
        digest, content = self.excerpt(raw, start, end)
        need(digest == row.get("sha256"), "Source excerpt hash does not match its range.")
        if "page" not in selector:
            selector["line"] = raw.count(b"\n", 0, start) + 1
            if "artifact" not in selector:
                self.regions[selector["file"]].add((start, end))
        return {**selector, "artifact": selector.get("artifact"), "path": relative,
                "start": start, "end": end, "sha256": digest, "text": content}

    def generate(self, file, *, artifact=None, lines=None, offsets=None, match=None, page=None, box=None):
        is_pdf = Path(file).suffix.lower() == ".pdf"
        selectors = sum(value is not None for value in (lines, offsets, match))
        need(selectors <= 1, "Choose one of --lines, --bytes or --match.")
        need(is_pdf or (page is None and box is None), "Page and box select a PDF region.")
        need(not (is_pdf and lines is not None), "Use a byte range or exact match within a PDF region.")
        need(is_pdf or selectors, "Select text with --lines, --bytes or --match.")
        raw, selector, relative = self.selection({"file": file, "artifact": artifact, "page": page, "box": box})
        need(not is_pdf or raw.strip(), "The PDF region contains no extractable text.")
        if lines is not None:
            first, last = lines
            rows = raw.splitlines(keepends=True)
            need(1 <= first <= last <= len(rows), "Source line range is outside the frozen file.")
            start = sum(map(len, rows[:first - 1]))
            end = start + sum(map(len, rows[first - 1:last]))
        elif offsets is not None:
            start, end = offsets
        elif match is not None:
            needle = text(match, "Exact source text").encode("utf-8")
            start = raw.find(needle)
            need(start >= 0, "Exact text was not found in the selected source.")
            need(raw.find(needle, start + 1) < 0, "Exact text occurs more than once. Select an explicit range.")
            end = start + len(needle)
        else:
            start, end = 0, len(raw)
        digest, content = self.excerpt(raw, start, end)
        return {"span": {**selector, "start": start, "end": end, "sha256": digest},
                "source_path": relative, "text": content}

    def residual_input(self):
        """Keep changes outside verified excerpts in the conservative scope."""
        result = {}
        for path, record in self.state["input"]["files"].items():
            if path not in self.regions:
                result[path] = record["sha256"]
                continue
            raw = self.files[(None, path)]
            start, fragments = 0, []
            for lower, upper in sorted(self.regions[path]):
                if lower > start:
                    fragments.append(raw[start:lower])
                start = max(start, upper)
            fragments.append(raw[start:])
            result[path] = sha(b"".join(fragments))
        return result


def contains(outer, inner):
    return (all(outer.get(key) == inner.get(key) for key in ("artifact", "file", "page", "box"))
            and outer["start"] <= inner["start"] < inner["end"] <= outer["end"])


def bind_declaration(binding, rows):
    row = dictionary(binding, "Lean declaration binding")
    name = text(row.get("name"), "Lean declaration name")
    if rows is not None:
        actual = rows.get(name)
        need(actual and row.get("type_sha256") == actual["expanded_type_fingerprint"],
             f"Missing or stale actual Lean declaration/type for {name}.")
    else:
        need(re.fullmatch("[a-f0-9]{64}", text(row.get("type_sha256"), "Lean type hash")),
             f"Invalid type fingerprint for {name}.")
    return name


def check_proved(row):
    return (row.get("is_proof") is True and row.get("kind") not in {"axiom", "quotient"}
            and (row.get("body_expr_repr") is not None or row.get("body_expr_archive") is not None)
            and not row.get("unsafe") and not row.get("partial") and set(row["axioms"]) <= AXIOMS)


def explicit_premise(row, name, parameter=None):
    matched = [entry for entry in row.get("explicit_premises", []) if entry["head"] == name
               and (parameter is None or entry["parameter"] == parameter)]
    return len(matched) == 1


def declaration_offsets(raw, position):
    need(isinstance(position, list) and len(position) == 4
         and all(type(value) is int and value >= 0 for value in position),
         "No exact source range for the compiled Lean declaration.")
    lines = raw.decode("utf-8").splitlines(keepends=True)
    start_line, start_col, end_line, end_col = position
    offsets = []
    for line, column in ((start_line, start_col), (end_line, end_col)):
        need(1 <= line <= len(lines) and column <= len(lines[line - 1]), "Invalid Lean source position.")
        offsets.append(len(("".join(lines[:line - 1]) + lines[line - 1][:column]).encode("utf-8")))
    need(offsets[0] < offsets[1], "Empty or reversed Lean declaration range.")
    return offsets


def trace(roots, rows, terminals, *, types=False):
    """Follow compiled references through helpers, without opening other mapped results."""
    paths, boundary = {}, set()
    queue = deque([(root,) for root in sorted(set(roots))])
    seen = set(roots)
    while queue:
        path = queue.popleft()
        row = rows.get(path[-1])
        if not row or "body_dependencies" not in row:
            boundary.add(path[-1])
            continue
        if types:
            dependencies = set(row["type_dependencies"]) | set(row["body_type_dependencies"])
        else:
            dependencies = row["body_dependencies"]
        for dependency in sorted(dependencies):
            if dependency in seen:
                continue
            seen.add(dependency)
            extended = (*path, dependency)
            paths[dependency] = list(extended)
            if dependency not in terminals:
                queue.append(extended)
    return paths, sorted(boundary)


def tex_references(spans):
    references = {}
    for span in spans:
        if not span["file"].lower().endswith(".tex"):
            continue
        raw = span["text"]
        active = tex_without_comments(raw)
        for match in REFERENCE.finditer(active):
            first = span["start"] + len(raw[:match.start()].encode("utf-8"))
            last = span["start"] + len(raw[:match.end()].encode("utf-8"))
            for key in {part.strip() for part in match[2].split(",")} - {""}:
                rid = f'{span["path"]}:{first}:{match[1]}:{key}'
                references[rid] = {"key": key, "command": match[1], "source": span["path"],
                                   "start": first, "end": last, "line": span["line"] + raw.count("\n", 0, match.start())}
    return dict(sorted(references.items()))


def source_evidence(run, state, report, rows=None, *, final=True, proof_ids=None, pdf_cache=None,
                    comparisons=(), negations=()):
    """Return deterministic, auditable evidence. No semantic decisions are made here."""
    import verification_manuscript as manuscript

    raw = report.get("source_registry")
    task = read_task(run, state)
    phase = "proof" if proof_ids is not None else "final" if final else "inventory"
    result = {"schema_version": SCHEMA, "status": "incomplete", "phase": phase,
              "input_sha256": state["input"]["sha256"], "proof_route_required": False,
              "diagnostics": [], "route_diagnostics": [], "statements": {}, "definitions": {},
              "results": {}, "uses": {}, "proofs": {}, "dependency_roles": {}}
    manuscript_policy = manuscript.enabled(state)
    if manuscript_policy:
        result["manuscript_policy"] = True
        if proof_ids is None:
            result.update(main_results={}, main_nodes=[])
        if final and proof_ids is None:
            result.update(contributions={}, findings={}, unregistered_main_nodes=[])
    diagnostics, route_diagnostics = result["diagnostics"], result["route_diagnostics"]
    route_ids = set(task["required_proof_ids"]) if task else set()
    proof_diagnostics = defaultdict(list)
    if route_ids:
        result["required_route_diagnostics"] = []

    def route_problem(message, nid=None):
        route_diagnostics.append(message)
        if task and nid is not None:
            proof_diagnostics[nid].append(message)
        if route_ids and (nid is None or nid in route_ids):
            result["required_route_diagnostics"].append(message)

    if task:
        result["verification_task"] = task
        result["proof_route_required"] = task["proof_route"] == "required"
        if task["required_source_ids"] or route_ids:
            inventory = set(report.get("inventory", []))
            math_kinds = {node["id"]: node.get("kind") for node in report.get("nodes", [])
                          if node.get("kind") not in NON_PROOF and node["id"] in inventory}
            missing = set(task["required_source_ids"]) - math_kinds.keys()
            if missing:
                diagnostics.append("Frozen task requires these mathematical source IDs: " + ", ".join(sorted(missing)))
            missing_proofs = route_ids - {nid for nid, kind in math_kinds.items() if kind != "definition"}
            if missing_proofs:
                diagnostics.append("Frozen task requires these proof-route nodes: " + ", ".join(sorted(missing_proofs)))
    if not isinstance(raw, dict) or raw.get("schema_version") != SCHEMA:
        diagnostics.append(f"Missing or unsupported source registry ({SCHEMA}).")
        return seal(result)
    if task:
        if "proof_route_required" in raw and raw["proof_route_required"] is not result["proof_route_required"]:
            diagnostics.append("Proof-route policy conflicts with the frozen Verifier task.")
    else:
        if type(raw.get("proof_route_required")) is not bool:
            diagnostics.append("Declare whether reproducing the original proof route is required.")
        result["proof_route_required"] = raw.get("proof_route_required") is True
    sources = FrozenSources(run, state, pdf_cache=pdf_cache)
    nodes = {node["id"]: node for node in report["nodes"]}
    math = {nid for nid, node in nodes.items() if node.get("kind") not in NON_PROOF}
    term_names = {nid: node.get("lean_declarations", []) for nid, node in nodes.items()}
    if proof_ids is not None:
        uses = {uid: use for uid, use in raw["uses"].items()
                if use["node"] in proof_ids and use["role"] == "proof"}
        result_ids = {use["result"] for use in uses.values()}
        raw = {**raw, "uses": uses, "definitions": {},
               "results": {rid: raw["results"][rid] for rid in sorted(result_ids)},
               "statements": {nid: raw["statements"][nid] for nid in sorted(proof_ids)},
               "proofs": {nid: raw["proofs"][nid] for nid in sorted(proof_ids)}}

    def collect(key, build):
        def issue(message, nid=None):
            if key == "proofs":
                route_problem(message, nid if nid in math else None)
            else:
                diagnostics.append(message)
        try:
            collection = dictionary(raw.get(key), key)
        except ValueError as error:
            issue(str(error))
            return
        for identifier, item in sorted(collection.items()):
            try:
                result[key][identifier] = build(identifier, item)
            except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
                issue(f"{key}/{identifier}: {error}", identifier)

    def spans(value, label):
        return [sources.span(span) for span in array(value, label)]

    def bridges(value):
        registered = sorted(bind_declaration(binding, rows) for binding in array(value, "Lean bridges"))
        if rows is not None:
            need(all(check_proved(rows[name]) for name in registered), "A Lean bridge requires a proved declaration.")
        return registered

    def statement(nid, value):
        need(nid in math, "Statement is outside the mathematical inventory.")
        selected = spans(value, "Statement spans")
        need(any(s["sha256"] == nodes[nid].get("source_excerpt_sha256")
                 and s["file_sha256"] == nodes[nid].get("source_sha256") for s in selected),
             "Statement must include the node's bound source excerpt.")
        return selected

    def definition(nid, value):
        data = dictionary(value, "Definition")
        node = nodes.get(nid, {})
        need(node.get("kind") == "definition" and node.get("numbered") is False,
             "A body-text definition must map to an unnumbered definition node.")
        number = data.get("number")
        need(type(number) is int and number > 0, "Supplementary number must be a positive integer.")
        roles = {"definition", "condition", "use"}
        excerpts = []
        for item in array(data.get("spans"), "Definition spans"):
            role = item["role"]
            need(role in roles, "Invalid source role for a definition span.")
            excerpts.append(sources.span(item) | {"role": role})
        need(any(s["role"] == "definition" for s in excerpts), "No definition-introducing excerpt.")
        selected = set(bind_declaration(x, rows) for x in array(data.get("lean"), "Lean definitions")) if final else set()
        if final:
            need(selected and selected == set(term_names[nid]), "Definition declarations differ from the node mapping.")
            if rows is not None:
                need(all(rows[name]["kind"] in {"definition", "abbreviation", "inductive", "opaque"}
                         and rows[name].get("is_proof") is False for name in selected),
                     "The Lean mapping must name actual definitions, predicates or structures.")
        users = names(data.get("used_by"), "Definition use sites")
        need(users <= math - {nid}, "A definition use site must be another mathematical node.")
        code = {}
        if rows is not None:
            for name in sorted(selected):
                row = rows[name]
                if row.get("source_range") and row.get("source_file"):
                    raw, path, digest = sources.file(row["source_file"], report["project_artifact"])
                    need(digest == row["source_sha256"], "Definition code is out of date.")
                    start, end = declaration_offsets(raw, row["source_range"])
                    code[name] = {"path": path, "text": raw[start:end].decode("utf-8")}
        return {"number": number, "definition": text(data.get("definition"), "Organized definition"),
                "scope": text(data.get("scope"), "Scope"), "spans": excerpts, "used_by": sorted(users),
                "declarations": sorted(selected), "code": code,
                "bridges": bridges(data.get("bridges", [])) if final else []}

    def external_result(rid, value):
        data = dictionary(value, "Referenced result")
        bound = sources.span(data["source"]) if data.get("source") is not None else None
        additional = array(data.get("additional_sources", []), "Additional external result spans")
        need(bound or not additional, "Additional external spans require a primary result span.")
        return {field: text(data.get(field), f"External result {field}") for field in
                ("bib_key", "version", "locator", "url")} | {
                    "source": bound, "correction": data.get("correction"),
                    "availability": "located" if bound else "unavailable",
                } | ({"additional_sources": [sources.span(item) for item in additional]} if additional else {})

    def external_use(uid, value):
        data = dictionary(value, "Citation use")
        rid, nid, role = data.get("result"), data.get("node"), data.get("role")
        need(rid in result["results"] and nid in nodes and role in {"proof", "context"},
             "Citation must refer to a registered result, node and role.")
        bound = sources.span(data.get("source"))
        description = text(data.get("application"), "Citation use/direction")
        base = {"result": rid, "node": nid, "role": role, "source": bound, "application": description}
        if role == "context":
            return base | {"status": "context"}
        need(nid in math, "An operative citation requires a mathematical node.")
        premises = []
        for item in array(data.get("premises"), "Premise matching"):
            hypothesis = text(item["hypothesis"], "Cited hypothesis")
            if "source" in item:
                evidence = sources.span(item["source"])
            elif "node" in item:
                need(item["node"] in math and (not manuscript_policy or item["node"] != nid),
                     "Unknown or circular node in citation premise mapping.")
                evidence = {"node": item["node"]}
            elif manuscript_policy and "missing" in item:
                evidence = {"missing": text(item["missing"], "Missing premise evidence")}
            else:
                raise ValueError("A cited premise requires a source excerpt or mathematical node.")
            premise = {"hypothesis": hypothesis, "evidence": evidence}
            if manuscript_policy:
                premise["id"] = text(item.get("id"), "Stable cited premise ID")
                if "hypothesis_source" in item:
                    premise["hypothesis_source"] = sources.span(item["hypothesis_source"])
                    cited = result["results"][rid]
                    need(any(contains(span, premise["hypothesis_source"])
                             for span in [cited["source"], *cited.get("additional_sources", [])] if span),
                         "Cited hypothesis is outside the registered external excerpts.")
            premises.append(premise)
        if manuscript_policy:
            names([item["id"] for item in premises], "Cited premise IDs")
        base |= {"premises": premises, "bridges": bridges(data.get("bridges", [])) if final else []}
        if not final:
            return base | {"status": "registered"}
        if manuscript_policy:
            base["applicability"] = manuscript.application(data.get("applicability"), base, rows)
        lean = dictionary(data.get("lean"), "Citation Lean evidence")
        status = lean.get("status")
        need(status in {"proved", "conditional", "different_route", "unresolved"}, "Invalid Lean citation status.")
        if status in {"unresolved", "different_route"}:
            return base | {"status": status, "reason": text(lean.get("reason"), "Citation disposition")}
        need(result["results"][rid]["source"] is not None, "The attributed citation statement is unavailable.")
        name = bind_declaration(lean, rows)
        value = base | {"status": status, "declaration": name, "type_sha256": lean["type_sha256"],
                        "coverage": text(lean.get("coverage"), "Lean citation coverage")}
        if status == "conditional":
            value["parameter"] = text(lean.get("parameter"), "Explicit Lean premise parameter")
        if rows is None:
            return value | {"status": "unverified"}
        actual = rows[name]
        value |= {"lean_type": actual["type"], "module": actual["module"],
                  "lean_version_sha256": actual.get("module_sha256") or actual.get("source_sha256")}
        if status == "proved":
            need(check_proved(actual), "Citation declaration is not a usable audited proof.")
        else:
            need(actual.get("returns_prop") is True and actual["kind"] in {"definition", "abbreviation"}
                 and (actual.get("body_expr_repr") is not None or actual.get("body_expr_archive") is not None)
                 and not actual.get("unsafe") and not actual.get("partial") and set(actual["axioms"]) <= AXIOMS,
                 "Conditional declaration must be an audited definition of a proposition.")
            roots = term_names[nid]
            need(roots and any(root in rows and explicit_premise(rows[root], name, value["parameter"])
                               for root in roots),
                 "Conditional premise is absent as a named explicit parameter in the public Lean type.")
        return value

    def proof(nid, value):
        data = dictionary(value, "Original proof")
        need(nid in math, "Proof is outside the mathematical inventory.")
        status = data.get("status")
        need(status in {"written", "cited", "unavailable"}, "Invalid original proof scope.")
        excerpts = spans(data.get("spans", []), "Original proof spans")
        if status != "unavailable":
            need(excerpts, "Original proof or citation spans are missing.")
        items = dictionary(data.get("steps", {}), "Proof steps")
        if status == "written":
            need(items, "No substantive steps were registered for the written proof.")
        steps = {}
        for sid, item in sorted(items.items()):
            item = dictionary(item, "Proof step")
            bound = sources.span(item.get("source"))
            need(any(contains(span, bound) for span in excerpts), f"{sid}: step lies outside the proof spans.")
            cited = names(item.get("citations", []), "Citations used in step")
            need(all(uid in result["uses"] and result["uses"][uid]["node"] == nid
                     and result["uses"][uid]["role"] == "proof"
                     and contains(bound, result["uses"][uid]["source"]) for uid in cited),
                 f"{sid}: citation use is missing, outside the step or belongs to a different node.")
            depends = names(item.get("uses", []), "Source prerequisites for step")
            need(depends <= math - {nid}, f"{sid}: unknown source proof dependency.")
            mapped = []
            fragments = array(item.get("lean", []), "Step Lean excerpts") if final else []
            for index, fragment in enumerate(fragments, start=1):
                try:
                    name = bind_declaration(fragment, rows)
                    project = report.get("project_artifact")
                    need(project, f"{sid}: no audited project for Lean excerpts.")
                    section = sources.span(fragment.get("source"), project=project)
                    if rows is not None:
                        actual = rows[name]
                        need(section["file"] == actual.get("source_file") and
                             section["file_sha256"] == actual.get("source_sha256"),
                             f"{sid}: Lean excerpt is outside the actual declaration's source file.")
                        lower, upper = declaration_offsets(sources.files[(project, section["file"])],
                                                           actual.get("source_range"))
                        need(lower <= section["start"] < section["end"] <= upper,
                             f"{sid}: Lean excerpt is outside the actual declaration's range.")
                    mapped.append({"name": name, "source": section})
                except (ValueError, TypeError, KeyError, OSError) as error:
                    if proof_ids is None:
                        raise
                    route_problem(f"{nid}/{sid}: Lean fragment {index}: {error}", nid)
            steps[sid] = {"source": bound, "claim": text(item.get("claim"), "Step claim"),
                          "uses": sorted(depends), "citations": sorted(cited), "lean": mapped}
        candidates = tex_references(excerpts)
        dispositions = dictionary(data.get("references", {}), "Proof reference dispositions")
        for rid in sorted(set(dispositions) - candidates.keys()):
            route_problem(f"{nid}: stale TeX reference {rid}.", nid)
        known_nodes = {dep for step in steps.values() for dep in step["uses"]}
        known_uses = {uid for step in steps.values() for uid in step["citations"]}
        for rid, occurrence in candidates.items():
            entry = dictionary(dispositions.get(rid, {}), "TeX reference disposition")
            role, target = entry.get("role"), entry.get("target")
            if role == "proof" and "cite" in occurrence["command"].lower() and target in known_uses:
                use = result["uses"][target]
                used = use["source"]
                valid = (result["results"][use["result"]]["bib_key"] == occurrence["key"]
                         and used["path"] == occurrence["source"]
                         and used["start"] <= occurrence["start"] < occurrence["end"] <= used["end"])
            elif role == "proof" and "cite" not in occurrence["command"].lower() and target in known_nodes:
                label = nodes[target].get("source_label")
                valid = label is None or label == occurrence["key"]
                valid &= any(step["source"]["path"] == occurrence["source"] and target in step["uses"]
                             and step["source"]["start"] <= occurrence["start"]
                             < occurrence["end"] <= step["source"]["end"] for step in steps.values())
            else:
                valid = role == "context" and isinstance(entry.get("reason"), str) and bool(entry["reason"].strip())
            if not valid:
                route_problem(f"{nid}: TeX reference awaiting disposition: {rid}.", nid)
            occurrence.update(role=role if valid else "unresolved", target=target if valid else None,
                              reason=entry.get("reason") if valid else None)
        return {"status": status, "spans": excerpts, "steps": steps, "references": candidates,
                "scanner": "tex" if any(s["file"].lower().endswith(".tex") for s in excerpts) else "agent_inventory"}

    collect("statements", statement)
    collect("definitions", definition)
    collect("results", external_result)
    collect("uses", external_use)
    collect("proofs", proof)
    if manuscript_policy and proof_ids is None:
        manuscript.main_results(raw, sources, result, nodes)
    if manuscript_policy and final and proof_ids is None:
        manuscript.collect(raw, sources, result, nodes, rows, negations)
        if "obligations" in raw or "repairs" in raw:
            from verification_assurance import collect as collect_local, enabled as local_enabled
            if local_enabled(state):
                collect_local(raw, sources, result, term_names, rows, comparisons, negations,
                              report.get("project_artifact"))
    unique_results = set()
    for rid, record in result["results"].items():
        identity = tuple(record[field] for field in ("bib_key", "version", "locator"))
        if identity in unique_results:
            diagnostics.append(f"{rid}: duplicate registration of the same external result.")
        unique_results.add(identity)
    unique_uses = set()
    for uid, record in result["uses"].items():
        use_source = record["source"]
        identity = (record["node"], record["result"], use_source["path"], use_source["start"], use_source["end"],
                    use_source.get("page"), tuple(use_source.get("box", [])))
        if identity in unique_uses:
            diagnostics.append(f"{uid}: duplicate registration of the same citation use.")
        unique_uses.add(identity)
    expected_statements = math if proof_ids is None else proof_ids
    if expected_statements != result["statements"].keys():
        diagnostics.append("Statement spans missing for: "
                           + ", ".join(sorted(expected_statements - result["statements"].keys())))
    expected_definitions = {nid for nid in math if nodes[nid].get("kind") == "definition"
                            and nodes[nid].get("numbered") is False} if proof_ids is None else set()
    if expected_definitions != result["definitions"].keys():
        diagnostics.append("Body-text definitions missing for: " + ", ".join(sorted(expected_definitions - result["definitions"].keys())))
    occupied = {}
    for nid, definition_row in result["definitions"].items():
        number = definition_row["number"]
        if number in occupied:
            diagnostics.append(f"Duplicate body-text definition number {number}: {occupied[number]}, {nid}.")
        occupied[number] = nid

    for nid in sorted(math):
        node = nodes[nid]
        try:
            typed = {role: names(node.get(role + "_dependencies"), role + " dependencies")
                     for role in ("statement", "proof")}
            operative = names(node.get("dependencies", []), "Operative dependencies")
            need((typed["statement"] | typed["proof"]) == operative,
                 "Statement and proof dependencies must cover exactly the operative edges.")
            invalid = operative - (math - {nid})
            need(not invalid, "Invalid operative prerequisites: " + ", ".join(sorted(invalid)))
            result["dependency_roles"][nid] = {role: sorted(edges) for role, edges in typed.items()}
        except (ValueError, TypeError) as error:
            diagnostics.append(f"{nid}: {error}")
    for nid, definition_row in result["definitions"].items():
        actual_users = {owner for owner, roles in result["dependency_roles"].items()
                        if any(nid in deps for deps in roles.values())}
        if actual_users != set(definition_row["used_by"]):
            diagnostics.append(f"{nid}: definition use sites disagree with the operative dependency graph.")
    if result["dependency_roles"].keys() == math:
        diagnostics.extend(source_graph_diagnostics({
            nid: {"math": True, "dependencies": set(edges["statement"]) | set(edges["proof"])}
            for nid, edges in result["dependency_roles"].items()}))
    if manuscript_policy and proof_ids is None:
        import verification_contract as contract
        if contract.enabled(state):
            try:
                contract.collect(raw, sources, result, report, rows, final=final)
                contract.bind_types(result, report, rows, sources)
            except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
                diagnostics.append(str(error))
    for nid in sorted(expected_statements):
        if ((not route_ids or nid in route_ids) and nodes[nid].get("kind") != "definition"
                and nid not in result["proofs"]):
            route_problem(f"{nid}: missing original proof record.", nid)
        if nid in result["proofs"]:
            steps = result["proofs"][nid]["steps"].values()
            observed = {dep for step in steps for dep in step["uses"]}
            expected = set(result["dependency_roles"].get(nid, {}).get("proof", []))
            if observed - expected:
                route_problem(f"{nid}: proof steps use prerequisites missing from proof_dependencies: "
                              + ", ".join(sorted(observed - expected)), nid)
            if expected - observed:
                route_problem(f"{nid}: registered proof prerequisites missing from the proof steps: "
                              + ", ".join(sorted(expected - observed)), nid)
            cited = {uid for step in steps for uid in step["citations"]}
            if cited != {uid for uid, use in result["uses"].items() if use["node"] == nid and use["role"] == "proof"}:
                route_problem(f"{nid}: proof steps do not cover all operative citation uses.", nid)
    if final:
        if rows is None:
            diagnostics.append("A current, receipt-bound Lean catalogue is required.")
        else:
            compare_routes(result, term_names, rows, route_problem, localize=proof_ids is not None)
    if task:
        for nid, proof_row in result["proofs"].items():
            proof_row["diagnostics"] = proof_diagnostics[nid]
    result["residual_input"] = sources.residual_input()
    result["status"] = "valid" if not diagnostics and not route_diagnostics else "incomplete"
    return seal(result)


def dependency_paths(needed, paths):
    result = {}
    for dependency, targets in needed:
        path = min((paths[name] for name in targets if name in paths), key=lambda p: (len(p), p), default=[])
        if not targets and dependency.startswith("citation:"):
            status = "conditional"
        else:
            status = ("direct" if len(path) == 2 else "via_helper" if path else
                      "not_traced" if targets else "insufficient_evidence")
        result[dependency] = {"status": status, "path": path}
    return result


def localized_step(step, needed, term_paths, rows, terminals):
    """Use actual bodies of reachable supporting declarations as step anchors."""
    names = {section["name"] for section in step["lean"]}
    anchors = sorted(name for name in (names & term_paths.keys() & rows.keys()) - terminals
                     if rows[name].get("body_expr_repr") is not None or "body_expr_archive" in rows[name])
    if not anchors:
        return {"scope": "whole_proof" if names else "unmapped", "anchors": {}}
    paths, types, evidence = {}, {}, {}
    for name in anchors:
        body_paths, boundary = trace([name], rows, terminals)
        type_paths, type_boundary = trace([name], rows, terminals, types=True)
        prefix = term_paths[name][:-1]
        evidence[name] = {"from_proof": term_paths[name],
                          "dependency_boundary": boundary, "type_boundary": type_boundary}
        for table, other in ((paths, body_paths), (types, type_paths)):
            for dependency, path in other.items():
                full = prefix + path
                previous = table.get(dependency)
                if previous is None or (len(full), full) < (len(previous), previous):
                    table[dependency] = full
    expected = {name for _, targets in needed for name in targets}
    return {"scope": "subproofs" if names == set(anchors) else "partial_subproofs",
            "anchors": evidence, "dependencies": dependency_paths(needed, paths),
            "type_only": {name: path for name, path in types.items() if name not in paths},
            "additional": {name: paths[name] for name in sorted((paths.keys() & terminals) - expected)}}


def compare_routes(result, declarations, rows, route_problem, *, localize=False):
    mapped = defaultdict(set)
    for nid, names_ in declarations.items():
        for name in names_:
            mapped[name].add(nid)
    citation_names = {use["declaration"] for use in result["uses"].values() if use.get("status") == "proved"}
    imported = {name for name, row in rows.items() if "module_sha256" in row}
    terminals = mapped.keys() | citation_names | imported
    usage_paths, deeper_citation_paths = {}, {}
    for nid, proof in result["proofs"].items():
        roots = declarations[nid]
        term_paths, boundary = trace(roots, rows, terminals)
        for use in result["uses"].values():
            if use["node"] == nid and use.get("status") == "proved" and use["declaration"] in roots:
                # The result can be proved as a source-facing target itself.
                name = use["declaration"]
                term_paths.setdefault(name, [name])
        usage_paths[nid] = term_paths
        if not roots or not any(name in rows and check_proved(rows[name]) for name in roots):
            route_problem(f"{nid}: actual mapped Lean proof bodies are unavailable or unaudited.", nid)
        # Compare source dependencies at their first mapped boundary. A step can
        # still cite the audited code of a helper inside a mapped proof.
        fragments = {section["name"] for step in proof["steps"].values() for section in step["lean"]}
        hidden = fragments.difference(roots, term_paths)
        fragment_paths = term_paths
        if hidden:
            deeper_paths, _ = trace(roots, rows, imported)
            fragment_paths = term_paths | {name: deeper_paths[name] for name in hidden & deeper_paths.keys()}
        type_paths, _ = trace(roots, rows, terminals, types=True)
        proof["dependency_boundary"] = boundary
        proof["type_only"] = {name: path for name, path in type_paths.items() if name not in term_paths}
        differences = {}
        expected = set()
        for sid, step in proof["steps"].items():
            for section in step["lean"]:
                name = section["name"]
                if name not in roots and name not in fragment_paths:
                    route_problem(f"{nid}/{sid}: Lean excerpt {name} is outside the audited proof paths.", nid)
            needed = [(f"source:{dep}", declarations[dep]) for dep in step["uses"]]
            for uid in step["citations"]:
                use = result["uses"][uid]
                if use.get("status") == "proved":
                    needed.append((f"citation:{uid}", [use["declaration"]]))
                elif use.get("status") == "conditional":
                    needed.append((f"citation:{uid}", []))
            expected.update(name for _, targets in needed for name in targets)
            step["dependencies"] = dependency_paths(needed, term_paths)
            for dependency, observation in step["dependencies"].items():
                if observation["status"] not in {"direct", "conditional"}:
                    differences[f"{sid}/{dependency}"] = {**observation, "step": sid, "target": dependency}
            if localize:
                local = step["localized"] = localized_step(step, needed, fragment_paths, rows, terminals)
                for dependency, observation in local.get("dependencies", {}).items():
                    if observation != step["dependencies"][dependency]:
                        differences[f"{sid}/local/{dependency}"] = {
                            **observation, "step": sid, "target": dependency, "scope": local["scope"]}
                for name, path in local.get("additional", {}).items():
                    differences[f"{sid}/local/lean:{name}"] = {"status": "additional", "path": path,
                                                               "step": sid, "target": name, "scope": local["scope"]}
        for name in sorted((term_paths.keys() & terminals) - expected):
            differences[f"lean:{name}"] = {"status": "additional", "path": term_paths[name], "target": name}
        proof["differences"] = differences
    for use in result["uses"].values():
        if use["status"] == "proved":
            nid, name = use["node"], use["declaration"]
            if nid not in usage_paths:
                usage_paths[nid], _ = trace(declarations[nid], rows, terminals)
            use["path"] = [name] if name in declarations[nid] else usage_paths[nid].get(name, [])
            if not use["path"]:
                # Keep first-boundary differences visible. A cited theorem can
                # still occur in the audited body of another mapped result.
                if nid not in deeper_citation_paths:
                    deeper_citation_paths[nid], _ = trace(declarations[nid], rows, imported)
                use["path"] = deeper_citation_paths[nid].get(name, [])
            if not use["path"]:
                use["status"] = "unverified"
                result["diagnostics"].append(f"{nid}: no audited proof path to cited {name}.")
        if use["status"] != "conditional":
            continue
        name = use["declaration"]
        origin = set(declarations[use["node"]])
        use["conditional_targets"] = {root: rows[root]["type"] for root in sorted(origin)
                                      if root in rows and explicit_premise(rows[root], name, use["parameter"])}
        for nid, roots in declarations.items():
            if nid == use["node"] or not roots:
                continue
            paths, _ = trace(roots, rows, origin)
            if not (origin & paths.keys()):
                continue
            applicable = [root for root in roots if root in rows and explicit_premise(rows[root], name)]
            use.setdefault("downstream", {})[nid] = "conditional" if applicable else "check_discharge"
            if applicable:
                use["conditional_targets"].update({root: rows[root]["type"] for root in sorted(applicable)})


def seal(result):
    return {**result, "sha256": fingerprint(result)}


def dimension_evidence(run, state, report, evidence, rows):
    """Produce independent statement and proof comparison inputs."""
    selectors = lambda spans: sorted({span["sha256"] for span in spans})
    registry_nodes = {}
    ready = (rows is not None and not evidence["diagnostics"]
             and all("body_dependencies" in row for row in rows.values()))
    snippets = {}
    if rows and report.get("project_artifact"):
        sources = FrozenSources(run, state)
        project = state["artifacts"][report["project_artifact"]]
        for filename, info in project["files"].items():
            if not filename.endswith(".lean"):
                continue
            path = run / project["path"] / filename
            try:
                path.resolve().relative_to(run.resolve())
                raw = path.read_bytes()
                need(sha(raw) == info["sha256"], "Stale frozen Lean code.")
                snippets[filename] = lean_declarations(raw.decode("utf-8"))
            except (OSError, ValueError):
                ready = False

    for node in report["nodes"]:
        nid = node["id"]
        if node.get("kind") in NON_PROOF:
            continue
        definition = evidence["definitions"].get(nid)
        proof = evidence["proofs"].get(nid, {})
        roles = evidence["dependency_roles"].get(nid, {})
        statement = {"excerpt_sha256": selectors(evidence["statements"].get(nid, [])),
                     "prerequisites": roles.get("statement", []), "kind": node.get("kind")}
        if definition:
            statement["definition"] = {"text": definition["definition"], "scope": definition["scope"],
                                       "excerpts": sorted((span["role"], span["sha256"])
                                                          for span in definition["spans"]),
                                       "bridges": definition["bridges"]}
        proof_evidence = {"excerpt_sha256": selectors(proof.get("spans", [])), "scope": proof.get("status"),
                          "prerequisites": roles.get("proof", []),
                          "steps": {key: {"claim": step["claim"], "source": step["source"]["sha256"],
                                          "uses": step["uses"], "citations": step["citations"],
                                          "lean": sorted((c["name"], c["source"]["sha256"]) for c in step["lean"])}
                                    for key, step in proof.get("steps", {}).items()}}
        uses = {}
        for uid, use in evidence["uses"].items():
            if use["node"] != nid or use["role"] != "proof":
                continue
            result = evidence["results"][use["result"]]
            external = {
                "source": result["source"]["sha256"] if result["source"] else None,
                "version": result["version"], "locator": result["locator"],
                "use_source": use["source"]["sha256"], "application": use["application"],
                "status": use["status"], "declaration": use.get("declaration"),
                "premises": [(item["hypothesis"], item["evidence"].get("sha256") or item["evidence"].get("node"))
                             for item in use["premises"]],
                "bridges": use["bridges"],
            }
            if "applicability" in use:
                application = use["applicability"]
                external.update(
                    applicability=application,
                    premise_sources=[(item["id"], item.get("hypothesis_source", {}).get("sha256"),
                                      item["evidence"].get("missing")) for item in use["premises"]],
                )
            uses[uid] = external
        proof_evidence["citations"] = uses
        names_ = node.get("lean_declarations", [])
        for name in names_ if rows else []:
            row = rows.get(name, {})
            found = snippets.get(row.get("source_file"), {}).get(name, [])
            if len(found) == 1:
                fragment = found[0]
                statement.setdefault("lean_excerpt_sha256", {})[name] = sha(fragment["statement"].encode("utf-8"))
                if fragment["proof"]:
                    proof_evidence.setdefault("lean_excerpt_sha256", {})[name] = sha(fragment["proof"].encode("utf-8"))
        registry_nodes[nid] = {"statement": statement, "proof": proof_evidence}
    return {"ready": ready, "nodes": registry_nodes, "roles": evidence["dependency_roles"],
            "residual": evidence.get("residual_input"),
            "definition_numbers": {nid: row["number"] for nid, row in evidence["definitions"].items()}}


def review_evidence(evidence, final_review):
    """Check exact review scope while preserving independent semantic judgements."""
    raw = (final_review or {}).get("source_evidence_review")
    result = {"definitions": {}, "uses": {}, "proofs": {}, "diagnostics": [],
              "formalization_blockers": [], "paper_blockers": [], "route_blockers": []}
    formal = result["formalization_blockers"]
    paper, route = result["paper_blockers"], result["route_blockers"]
    if not isinstance(raw, dict) or raw.get("evidence_sha256") != evidence["sha256"]:
        route.append("Independent review of the current proof-route evidence is missing.")
        if evidence["definitions"] or any(use["role"] == "proof" for use in evidence["uses"].values()):
            formal.append("Independent review of the current definition/citation registry is missing.")
        return result

    def decisions(value, expected, allowed, label, *, detail=None):
        rows = {}
        try:
            table = dictionary(value, label)
            need(table.keys() == set(expected), f"{label} must cover exactly the registered IDs.")
            for identifier, entry in table.items():
                item = dictionary(entry, label)
                decision = item.get("decision")
                need(decision in allowed, f"{label}/{identifier}: invalid decision.")
                checked = {"decision": decision, "reason": text(item.get("reason"), "Review reason")}
                rows[identifier] = checked | (detail(identifier, item) if detail else {})
        except (ValueError, TypeError) as error:
            result["diagnostics"].append(str(error))
            return {}
        return rows

    result["definitions"] = decisions(raw.get("definitions"), evidence["definitions"],
                                      {"consistent", "different", "unresolved"}, "Definitions")
    for nid in evidence["definitions"]:
        if result["definitions"].get(nid, {}).get("decision") != "consistent":
            formal.append(f"{nid}: body-text definition semantics have not passed independent review.")
    current = evidence.get("manuscript_policy") is True
    uses = {uid: use for uid, use in evidence["uses"].items()
            if use["role"] == "proof" or (current and evidence["phase"] == "final")}

    def review_use(uid, entry):
        use = uses[uid]
        attribution = entry.get("attribution")
        need(attribution in ("correct", "incorrect", "unresolved"), f"{uid}: review citation attribution.")
        need(attribution != "correct" or evidence["results"][use["result"]]["source"],
             f"{uid}: correct attribution needs the exact external excerpt.")
        if use["role"] == "context":
            need(entry["decision"] == "context", f"{uid}: a context citation has no proof applicability.")
            return {"attribution": attribution}
        need(entry["decision"] != "context", f"{uid}: review applicability of this operative citation.")
        matching = use["applicability"]["premises"]
        premises = decisions(entry.get("premises"), matching,
                             {"met", "missing", "unresolved"}, f"{uid} premise review")
        need(premises.keys() == matching.keys(), f"{uid}: review every premise at this use.")
        if entry["decision"] == "applicable":
            need(all(premises[pid]["decision"] == "met" and premise["state"] == "matched"
                     for pid, premise in matching.items()), f"{uid}: an applicable use needs all premises met.")
        return {"attribution": attribution, "premises": premises}

    result["uses"] = decisions(raw.get("uses"), uses,
                               {"applicable", "not_applicable", "unresolved"} | ({"context"} if current else set()),
                               "Citation uses", detail=review_use if current else None)
    for uid, use in uses.items():
        entry = result["uses"].get(uid, {})
        if current and entry.get("attribution") != "correct":
            paper.append(f"{use['node']}/{uid}: attribution of the cited result has not been established.")
        if use["role"] == "proof" and entry.get("decision") != "applicable":
            paper.append(f"{use['node']}/{uid}: applicability of the original citation has not been established.")
            if use["status"] in {"proved", "conditional"}:
                formal.append(f"{use['node']}/{uid}: the recorded Lean use still needs applicability review.")
    table = raw.get("proofs")
    entries = table if isinstance(table, dict) else {}
    route_ids = set(evidence.get("verification_task", {}).get("required_proof_ids", []))
    required = route_ids or evidence["proofs"].keys()
    if evidence.get("phase") == "proof":
        required = required & evidence["proofs"].keys()
    for nid, proof in evidence["proofs"].items():
        required_here = nid in required
        if not required_here and nid not in entries:
            continue
        entry = entries.get(nid, {})
        normalized = decisions({nid: entry}, [nid],
                               {"faithful", "different_valid_route", "failed", "not_in_manuscript", "unresolved"},
                               "Proof route").get(nid, {})
        if not normalized:
            if required_here:
                route.append(f"{nid}: original proof route still needs an independent verdict.")
            continue
        decision = normalized["decision"]
        steps = decisions(entry.get("steps"), proof["steps"],
                          {"corresponds", "different", "unresolved"}, f"{nid} steps")
        differences = decisions(entry.get("differences"), proof.get("differences", {}),
                                {"explained", "different", "unresolved"}, f"{nid} dependencies")
        reviewed = (len(steps) == len(proof["steps"]) and len(differences) == len(proof.get("differences", {})))
        has_diagnostics = (bool(proof["diagnostics"]) if "diagnostics" in proof else
                           any(message.startswith((nid + ":", nid + "/", "proofs/" + nid + ":"))
                               for message in evidence["route_diagnostics"]))
        positive = (reviewed and proof["status"] == "written"
                    and all(step["lean"] for step in proof["steps"].values())
                    and all(item["decision"] == "corresponds" for item in steps.values())
                    and all(item["decision"] == "explained" for item in differences.values())
                    and "differences" in proof
                    and not has_diagnostics)
        if decision == "faithful" and not positive:
            normalized["decision"] = "unresolved"
            normalized["reason"] = "Evidence for each original step and dependency difference is still required."
        if decision == "different_valid_route" and (not reviewed or "differences" not in proof):
            normalized["decision"] = "unresolved"
            normalized["reason"] = "The current dependency/step comparison is incomplete."
        if decision == "not_in_manuscript" and proof["status"] == "written":
            normalized["decision"] = "unresolved"
            normalized["reason"] = "The report registers an original written proof."
        result["proofs"][nid] = normalized | {"steps": steps, "differences": differences}
        if required_here and normalized["decision"] != "faithful":
            route.append(f"{nid}: original proof route has not been reproduced.")
    if not isinstance(table, dict) or not required <= entries.keys() <= evidence["proofs"].keys():
        route.append("Proof route decisions must cover the frozen route targets and refer only to registered proofs."
                     if route_ids else "Proof route decisions must cover exactly the registered proofs.")
    if current and "contributions" in evidence:
        from verification_manuscript import review_manuscript
        review_manuscript(evidence, raw, result, decisions)
        if "obligations" in evidence or "repairs" in evidence:
            from verification_assurance import review as review_local
            review_local(evidence, raw, result, decisions)
        if "contract" in evidence:
            from verification_contract import review as review_contract
            try:
                review_contract(evidence, raw, result, decisions)
            except (ValueError, KeyError, TypeError) as error:
                result["diagnostics"].append(str(error))
    return result
