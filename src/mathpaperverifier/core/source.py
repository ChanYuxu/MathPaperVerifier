"""Source excerpts and TeX references are mechanically bound to frozen bytes."""
from collections import Counter
import hashlib
import re

from .traversal import source_parents, walk
from .contracts import ContractError, require, index_by_id
from .files import inside, tree_manifest


def span_binding(span, root):
    from .policy import source_span
    binding = source_span(span, root)
    text = inside(root, span["file"]).read_text()
    start = sum(len(line) for line in text.splitlines(keepends=True)[:span["start_line"]-1]) + binding["offsets"]["start"]
    return {**binding, "start_offset": start, "end_offset": start + len(span["excerpt"])}


def passage_identity(span, root):
    bound = span_binding(span, root)
    return bound["file"], bound["start_offset"], bound["end_offset"]


def tex_references(root):
    result = []
    for name in tree_manifest(root):
        if not name.endswith(".tex"):
            continue
        text = inside(root, name).read_text()
        masked = list(text)
        for match in re.finditer(r"(?<!\\)%[^\n]*", text):
            masked[match.start():match.end()] = " " * len(match[0])
        for match in re.finditer(r"\\(ref|eqref|autoref|cref|Cref|cite|citep|citet)(?:\[[^\]]*\])*\{([^{}]+)\}", "".join(masked)):
            line = text.count("\n", 0, match.start()) + 1
            line_start = text.rfind("\n", 0, match.start()) + 1
            end_line = text.count("\n", 0, match.end()) + 1
            for target in match[2].split(","):
                result.append({"id": "ref:" + hashlib.sha256((name + ":" + str(match.start()) + ":" + target.strip()).encode()).hexdigest()[:20],
                               "command": match[1], "target": target.strip(), "start_offset": match.start(), "end_offset": match.end(),
                               "source": {"file": name, "start_line": line, "end_line": end_line,
                                          "excerpt": text[match.start():match.end()],
                                          "offsets": {"start": match.start() - line_start, "end": match.end() - line_start}}})
    return result


def local_proof_reference(row, candidate, node, premises, view):
    """An earlier binding inside a proof is not an edge from a theorem to itself."""
    step = next((step for step in node["proof_steps"] if step["id"] == row.get("local_step")), None)
    premise = premises.get(row.get("local_premise"))
    require(row["role"] == "proof" and row["use"] is None and step and premise and premise["node"] == node["id"]
            and premise["id"] in step["premises"], "A within-item proof reference needs its consuming inference and available premise.")
    require(premise["kind"] in {"definition", "hypothesis", "earlier_result"} and node["id"] not in premise["dependencies"],
            "A within-item proof reference must not assume its whole conclusion.")
    earlier = span_binding(premise["source"], view)
    here = span_binding(step["source"], view)
    require(earlier["file"] == here["file"] == candidate["source"]["file"]
            and earlier["end_offset"] <= candidate["start_offset"]
            and here["start_offset"] <= candidate["start_offset"] < here["end_offset"],
            "The local proof reference does not use an earlier source premise at the registered inference.")
    tag = r"\\label\s*\{\s*" + re.escape(candidate["target"]) + r"\s*\}"
    text = re.sub(r"(?<!\\)%[^\n]*", "", premise["source"]["excerpt"])
    require(re.search(tag, text), "The earlier local premise must bind the exact referenced TeX label.")
    if premise["kind"] == "earlier_result":
        derived = next((step for step in node["proof_steps"] if step["id"] == premise["step"]), None)
        require(derived and derived != step, "An earlier local result needs a different registered inference.")
        prior = span_binding(derived["source"], view)
        require(prior["file"] == here["file"] and prior["start_offset"] <= earlier["start_offset"] < prior["end_offset"]
                and prior["end_offset"] <= here["start_offset"],
                "The inference supplying this reference must precede the consuming inference.")
    elif node["kind"] not in {"construction", "definition"}:
        require(node["proof_source"], "A local proof premise needs a registered proof passage.")
        bound = span_binding(node["proof_source"], view)
        require(bound["file"] == earlier["file"] and bound["start_offset"] <= earlier["start_offset"]
                and earlier["end_offset"] <= bound["end_offset"],
            "An item's own statement cannot be registered as a proof premise.")


def reference_occurrences(inventory, view, references):
    """Bind references in item passages and explicitly registered background sites.

    A roadmap may sit between items. Only an exact independently registered
    background command can extend the review set at that single position.
    Neither an operative edge nor a larger context is inferred from it.
    """
    by_key = {}
    for row in inventory["references"]:
        key = row["node"], row["command"], row["target"], row["source"]["file"]
        by_key.setdefault(key, []).append((row, span_binding(row["source"], view)))
    for node in inventory["nodes"]:
        nid = node["id"]
        spans = [node["source"], *([node["proof_source"]] if node["proof_source"] and node["scope_role"] == "target" else []),
                 *[row["span"] for row in node["sources"] if row["role"] != "proof" or node["scope_role"] == "target"]]
        bounds = [span_binding(span, view) for span in spans]
        for candidate in references:
            key = nid, candidate["command"], candidate["target"], candidate["source"]["file"]
            left, right = candidate["start_offset"], candidate["end_offset"]
            enclosed = any(bound["file"] == key[3] and bound["start_offset"] <= left < bound["end_offset"]
                           for bound in bounds)
            registered = [
                row for row, bound in by_key.get(key, [])
                if bound["start_offset"] <= left < right <= bound["end_offset"]
                and (enclosed or (
                    row["role"] == "background" and "label_owner" not in row
                    and (bound["start_offset"], bound["end_offset"]) == (left, right)
                ))
            ]
            if enclosed or registered:
                yield nid, node, candidate, registered


def _registration_gaps(inventory, matches):
    """Check the reverse direction so a submitted row cannot silently disappear."""
    for row in inventory["references"]:
        sites = matches.get(id(row), set())
        if len(sites) != 1:
            yield {"node": row["node"], "id": None, "command": row["command"], "target": row["target"],
                   "source": row["source"], "registrations": 1, "occurrences": sorted(sites),
                   "error": "Bind each registration to one exact occurrence in the item. "
                            "For separate background text use the exact command extent."}


def reference_coverage(inventory, view, references):
    """Every missing or multiply registered occurrence and every unbound row."""
    gaps, matches = [], {}
    for nid, _, site, registered in reference_occurrences(inventory, view, references):
        for row in registered:
            matches.setdefault(id(row), set()).add(site["id"])
        if len(registered) != 1:
            gaps.append({"node": nid, "id": site["id"], "command": site["command"], "target": site["target"],
                         "source": site["source"], "registrations": len(registered)})
    gaps.extend(_registration_gaps(inventory, matches))
    return gaps


def embedded_reference(row, nodes, view):
    """A TeX label can name the lemma containing the definition actually used.

    The printed item and the mathematical input must both be registered.
    The author explicitly selects the part. Independent review still decides
    whether it suffices, or the lemma itself is also used.
    """
    parent = nodes.get(row["label_owner"])
    part = nodes.get(row["resolved_node"])
    require(parent and part and row["node"] in nodes and
            len({row["node"], parent["id"], part["id"]}) == 3 and
            row["role"] in {"statement", "proof"} and not row["command"].startswith("cite")
            and row["use"] is None and "local_step" not in row and "local_premise" not in row
            and row["reason"].strip(), "A component reference needs two distinct nonlocal items and its reason.")
    require(parent.get("tex_label") == row["target"] and row["target"].strip() and
            sum(n.get("tex_label") == row["target"] for n in nodes.values()) == 1,
            "The printed reference must have a unique registered label owner.")
    require(part.get("kind") in {"definition", "construction"} and part.get("parent_item") == parent["id"]
            and part["id"] in parent["statement_dependencies"],
            "Select a registered definition or construction that the printed statement uses.")
    file, left, right = passage_identity(parent["source"], view)
    name, start, end = passage_identity(part["source"], view)
    require(file == name and left <= start < end <= right and (left, right) != (start, end),
            "The referenced part must be strictly inside its printed statement.")
    pattern = re.compile(r"\\label\s*\{\s*" + re.escape(row["target"]) + r"\s*\}")
    labels = []
    for path in view.rglob("*.tex"):
        relative = path.relative_to(view).as_posix()
        raw = inside(view, relative).read_text()
        text = re.sub(r"(?<!\\)%[^\n]*", lambda m: " " * len(m[0]), raw)
        labels.extend((relative, m.start(), m.end()) for m in pattern.finditer(text))
    require(len(labels) == 1 and labels[0][0] == file and left <= labels[0][1] < labels[0][2] <= right,
            "The frozen TeX label is missing, ambiguous or outside its printed statement.")
    require(part["id"] in nodes[row["node"]][row["role"] + "_dependencies"],
            "The resolved component is absent from its mathematical dependency graph.")
    return {"label_owner": parent["id"], "label_source": parent["source"],
            "input": part["id"], "input_source": part["source"]}


_HEADING = re.compile(r"(?<!\\)\\(part|chapter|section|subsection|subsubsection|paragraph|subparagraph)\b")
_RANK = "part chapter section subsection subsubsection paragraph subparagraph".split()


def section_proof_input(row, candidate, nodes, premises, view):
    """A printed section pointer and the earlier result used there are distinct.

    Only accept a literal heading and unique adjacent label in one source file.
    The author must choose the mathematical input. A matching location by itself
    never establishes either a dependency or its adequacy.
    """
    nid, target = row["node"], row["resolved_node"]
    require(nodes and nid in nodes and target in nodes and nid != target and row["role"] == "proof"
            and row["use"] is None and row["reason"].strip() and row["command"] in {"ref","autoref","cref","Cref"}
            and row["command"] == candidate["command"] and row["target"] == candidate["target"]
            and target in nodes[nid]["proof_dependencies"],
            "An operative cross-reference has no exact source item. For a section, bind the actual "
            "result as resolved_node, proof dependency and premise at the consuming step.")
    site = span_binding(row["source"], view)
    file, start, end = passage_identity(nodes[target]["source"], view)
    left, right = candidate["start_offset"], candidate["end_offset"]
    require(file == site["file"] == candidate["source"]["file"] and end <= left
            and site["start_offset"] <= left < right <= site["end_offset"],
            "A section reference needs an earlier input and the exact occurrence in the same file.")
    tag = re.compile(r"(?<!\\)\\label\s*\{\s*" + re.escape(row["target"]) + r"\s*\}")
    hits = []
    for name in tree_manifest(view):
        if not name.endswith(".tex"):
            continue
        text = re.sub(r"(?<!\\)%[^\n]*", lambda m: " " * len(m[0]), inside(view, name).read_text())
        hits.extend((name, text, m) for m in tag.finditer(text))
    require(len(hits) == 1 and hits[0][0] == file,
            "A section proof reference needs one unique printed section label.")
    _, text, label = hits[0]
    headings = list(_HEADING.finditer(text))
    heading = next((m for m in reversed(headings) if m.start() < label.start()), None)
    require(heading and not text[text.rfind("\n", 0, heading.start())+1:heading.start()].strip()
            and re.fullmatch(r"\s*(?:\[[^\[\]]*\]\s*)?\{(?:[^{}]|\{[^{}]*\})*\}\s*",
                                     text[heading.end():label.start()]),
            "The label is not attached to a supported numbered heading.")
    boundary = next((m.start() for m in headings if m.start() > label.start()
                     and _RANK.index(m[1]) <= _RANK.index(heading[1])), len(text))
    stop = re.search(r"\\(?:appendix\b|end\s*\{document\}|begin\s*\{thebibliography\})", text[label.end():])
    if stop:
        boundary = min(boundary, label.end()+stop.start())
    require(label.end() <= start < end <= boundary and left >= boundary,
            "Select an earlier result inside the referenced section, before its next peer or parent.")
    links = []
    for step in nodes[nid]["proof_steps"]:
        location = span_binding(step["source"], view)
        if location["file"] != file or not location["start_offset"] <= left < right <= location["end_offset"]:
            continue
        for pid in step["premises"]:
            premise = premises.get(pid)
            if (premise and premise["node"] == nid and premise["kind"] in {"definition", "earlier_result"}
                    and target in premise["dependencies"]):
                links.append({"step": step["id"], "premise": pid})
    require(links, "A section proof input must be an explicit premise at the exact consuming inference.")
    return {"file": file, "heading": text[heading.start():label.end()], "level": heading[1],
            "heading_line": text.count("\n", 0, heading.start()) + 1,
            "body_offsets": [label.end(), boundary], "input_source": nodes[target]["source"], "uses": links}


def verify_reference(nid, node, candidate, registered, labels, premises, view, *, nodes=None):
    require(len(registered) == 1, f"{nid}: resolve each original reference occurrence: {candidate['source']['excerpt']}")
    row = registered[0]
    assigned = labels.get(candidate["target"])
    if "label_owner" in row:
        require(nodes and assigned == row["label_owner"] and row["target"] == candidate["target"]
                and row["command"] == candidate["command"] and row["node"] == nid,
                "The reference part must name its exact printed TeX occurrence.")
        binding = embedded_reference(row, nodes, view)
        site = span_binding(row["source"], view)
        require(site["file"] == candidate["source"]["file"] and
                site["start_offset"] <= candidate["start_offset"] < candidate["end_offset"] <= site["end_offset"],
                "The printed occurrence is outside the supplied source span.")
        if row["role"] == "proof":
            require(any(step_site["file"] == site["file"] and
                        step_site["start_offset"] <= candidate["start_offset"] < candidate["end_offset"] <= step_site["end_offset"]
                        and any(pid in premises and premises[pid]["node"] == nid and
                                premises[pid]["kind"] in {"definition", "earlier_result"} and
                                row["resolved_node"] in premises[pid]["dependencies"] for pid in step["premises"])
                        for step in node["proof_steps"] for step_site in [span_binding(step["source"], view)]),
                    "Bind the referenced definition at its consuming proof step.")
        return {"node": nid, "candidate": candidate, "resolution": row, "embedded_input": binding}
    local = (row["role"] == "proof" and not candidate["command"].startswith("cite")
             and row["resolved_node"] == nid
             and (assigned == nid or assigned is None and row.get("local_step") and row.get("local_premise")))
    if local:
        local_proof_reference(row, candidate, node, premises, view)
        if assigned is None:
            tag = r"\\label\s*\{\s*" + re.escape(candidate["target"]) + r"\s*\}"
            labels_in_source = sum(len(re.findall(tag, re.sub(r"(?<!\\)%[^\n]*", "", path.read_text())))
                                   for path in view.rglob("*.tex"))
            require(labels_in_source == 1, "The internal proof label is ambiguous in the frozen TeX source.")
    else:
        require("local_step" not in row and "local_premise" not in row,
                "A local proof reference record must resolve to the same mathematical item.")
    if row["role"] != "background":
        if candidate["command"].startswith("cite"):
            require(row["use"], "An operative TeX citation needs its own application record.")
        elif not local and assigned is None and row["role"] == "proof" and row["resolved_node"]:
            require(row["node"] == nid, "A section reference cannot change its consumer.")
            binding = section_proof_input(row, candidate, nodes, premises, view)
            return {"node": nid, "candidate": candidate, "resolution": row, "section_input": binding}
        elif not local:
            require(row["resolved_node"] == labels.get(candidate["target"]) and row["resolved_node"], "An operative cross-reference has no exact source item.")
            require(row["resolved_node"] in node[row["role"] + "_dependencies"], "The resolved cross-reference is absent from its mathematical dependency graph.")
    return {"node": nid, "candidate": candidate, "resolution": row, **({"scope": "local_proof"} if local else {})}


def _adjacent_equation_label(row, candidate, node, premises, view):
    """Recover only terminal punctuation and the exact TeX label of a quoted display.

    The writer already chose the premise and both steps. Never infer a
    formula, proof dependency or a role from proximity.
    """
    premise = premises.get(row["local_premise"])
    if (not premise or premise.get("kind") != "earlier_result" or not node.get("proof_source")
            or row["role"] != "proof" or candidate["command"] not in {"ref", "eqref"}
            or not re.fullmatch(r"[\w:./-]+", candidate["target"])):
        return
    source = premise["source"]
    if (not source["file"].endswith(".tex") or source["start_line"] != source["end_line"]
            or not source["excerpt"].strip() or re.search(r"\\(?:begin|end|label|tag)\b|[%&]", source["excerpt"])):
        return
    before = span_binding(source, view)
    i = source["start_line"] - 1
    lines = inside(view, source["file"]).read_text().splitlines()
    if (not 0 < i < len(lines)-1 or lines[i-1].strip() != r"\begin{equation}"
            or lines[i+1].strip() != r"\end{equation}"):
        return
    text = lines[i]
    start, end = before["offsets"]["start"], before["offsets"]["end"]
    tag = r"[ \t]*[.,;]?[ \t]*\\label[ \t]*\{[ \t]*" + re.escape(candidate["target"]) + r"[ \t]*\}"
    if text[:start].strip() or not re.fullmatch(tag, text[end:].rstrip(" \t")):
        return
    stop = len(text.rstrip(" \t"))
    extended = {**source, "excerpt": text[start:stop], "offsets": {"start": start, "end": stop}}
    after = span_binding(extended, view)
    by_id = index_by_id(node["proof_steps"])
    if (len(by_id) != len(node["proof_steps"]) or premise.get("step") not in by_id
            or row["local_step"] not in by_id):
        return
    for outer in (node["proof_source"], by_id[premise["step"]]["source"]):
        bound = span_binding(outer, view)
        if not (bound["file"] == after["file"] and bound["start_offset"] <= after["start_offset"]
                and after["end_offset"] <= bound["end_offset"]):
            return
    use = span_binding(by_id[row["local_step"]]["source"], view)
    if candidate["end_offset"] > use["end_offset"]:
        return
    return {"before": source, "after": extended, "before_sha256": before["excerpt_sha256"],
            "after_sha256": after["excerpt_sha256"], "source_sha256": before["source_sha256"]}


def derive_local_reference_targets(inventory, view, references):
    """Complete an explicitly bound local proof occurrence with its owner ID."""
    if not any(row["resolved_node"] is None and row.get("local_step") and row.get("local_premise")
               for row in inventory["references"]):
        return []
    labels = {node["tex_label"]: node["id"] for node in inventory["nodes"] if node["tex_label"]}
    premises = index_by_id(inventory["premises"])
    derived = []
    for nid, node, candidate, registered in reference_occurrences(inventory, view, references):
        if len(registered) != 1:
            continue
        row = registered[0]
        if row["resolved_node"] is not None or not row.get("local_step") or not row.get("local_premise"):
            continue
        proposal = {**row, "resolved_node": nid}
        extended = None
        try:
            scope = verify_reference(nid, node, candidate, [proposal], labels, premises, view)
        except ContractError:
            if candidate["target"] in labels or len(premises) != len(inventory["premises"]):
                continue
            try:
                extended = _adjacent_equation_label(row, candidate, node, premises, view)
                if not extended:
                    continue
                pid = row["local_premise"]
                repaired = {**premises, pid: {**premises[pid], "source": extended["after"]}}
                scope = verify_reference(nid, node, candidate, [proposal], labels, repaired, view)
            except ContractError:
                continue  # Keep the original failure for the writer.
        if scope.get("scope") == "local_proof":
            if extended:
                premises[row["local_premise"]]["source"] = extended["after"]
            row["resolved_node"] = nid
            derived.append({"node": nid, "ref": candidate["id"], "source": candidate["source"],
                            "step": row["local_step"], "premise": row["local_premise"],
                            **({"label_binding": extended} if extended else {})})
    return derived


def bind_split_proof_reference(row, reference, node, target, nodes, premises, view):
    """Resolve an explicit local fact to the separately registered source item."""
    if row["resolved_node"] not in (None, node["id"]) or target["parent_item"] != node["id"]:
        return False
    try:
        local_proof_reference(row, reference, node, premises, view)
    except ContractError:
        return False
    premise = premises[row["local_premise"]]
    if premise["kind"] not in {"definition", "earlier_result"}:
        return False
    cited = span_binding(target["source"], view)
    earlier = span_binding(premise["source"], view)
    step = next(step for step in node["proof_steps"] if step["id"] == row["local_step"])
    consuming = span_binding(step["source"], view)
    if (cited["file"] != earlier["file"] or cited["start_offset"] > earlier["start_offset"]
            or earlier["end_offset"] > cited["end_offset"] or consuming["end_offset"] < reference["end_offset"]):
        return False
    for nid in walk([target["id"]], lambda key: source_parents(nodes[key])):
        if nid == node["id"] or nid not in nodes:
            return False
    if target["id"] not in premise["dependencies"]:
        premise["dependencies"].append(target["id"])
    if target["id"] not in node["proof_dependencies"]:
        node["proof_dependencies"].append(target["id"])
    row["resolved_node"] = target["id"]
    return True


def duplicate_premise_pointer(row, reference, node, nodes, labels, premises, view):
    """Recognize an already-consumed local premise copied into a citation-only field."""
    premise = premises.get(row["use"])
    nid, target = node["id"], row["resolved_node"]
    if (not premise or "local_step" in row or "local_premise" in row
            or row["command"] != reference["command"] or row["target"] != reference["target"]
            or row["node"] != nid or row["role"] != "proof" or target not in nodes or target == nid
            or premise["node"] != nid or premise["kind"] not in {"definition","earlier_result"}
            or target not in premise["dependencies"] or target not in node["proof_dependencies"]):
        return None
    try:
        matches = []
        for step in node["proof_steps"]:
            if premise["id"] not in step["premises"]:
                continue
            file, start, end = passage_identity(step["source"], view)
            if (file == reference["source"]["file"]
                    and start <= reference["start_offset"] < reference["end_offset"] <= end):
                matches.append(step["id"])
        if len(matches) != 1:
            return None
        # Run the ordinary reference check on the proposed routing. In
        # particular, a section pointer must identify the exact earlier input.
        verify_reference(nid, node, reference, [{**row,"use":None}], labels, premises, view, nodes=nodes)
    except ContractError:
        return None
    return {"node":nid, "target":target, "ref":reference["id"], "source":reference["source"],
            "step":matches[0], "premise":premise["id"], "redundant_use":row["use"]}


def normalize_nonlocal_reference_links(inventory, view, references):
    """Canonicalize a nonlocal proof reference whose consuming link is already recorded."""
    if not any((row.get("local_step") and row.get("local_premise"))
               or (row.get("use") and not row["command"].startswith("cite")) for row in inventory["references"]):
        return []
    counted = Counter(row["tex_label"] for row in inventory["nodes"] if row["tex_label"])
    uses = {u["id"] for u in inventory.get("citation_uses", ())}
    premise_counts = Counter(p["id"] for p in inventory["premises"])
    labels = {row["tex_label"]: row["id"] for row in inventory["nodes"] if counted[row["tex_label"]] == 1}
    nodes = index_by_id(inventory["nodes"])
    premises = index_by_id(inventory["premises"])
    changes = []
    for nid, node, reference, registered in reference_occurrences(inventory, view, references):
        if len(registered) != 1:
            continue
        row = registered[0]
        target = labels.get(reference["target"])
        if reference["command"].startswith("cite"):
            continue
        if row["use"] is not None:
            if (row["use"] not in uses and premise_counts[row["use"]] == 1
                    and counted[reference["target"]] <= 1
                    and (record := duplicate_premise_pointer(row, reference, node, nodes, labels, premises, view))):
                changes.append(record)
                row["use"] = None
            continue
        if not target or target == nid or row["role"] != "proof":
            continue
        split = row["resolved_node"] != target
        if split and not bind_split_proof_reference(row, reference, node, nodes[target], nodes, premises, view):
            continue
        step = next((step for step in node["proof_steps"] if step["id"] == row.get("local_step")), None)
        premise = premises.get(row.get("local_premise"))
        if (not step or not premise or premise["node"] != nid or premise["id"] not in step["premises"]
                or premise["kind"] not in {"definition", "earlier_result"} or target not in premise["dependencies"]):
            continue
        bounds = span_binding(step["source"], view)
        if not (bounds["file"] == reference["source"]["file"] and bounds["start_offset"] <= reference["start_offset"]
                and reference["end_offset"] <= bounds["end_offset"]):
            continue
        proposed = {key: value for key, value in row.items() if key not in {"local_step", "local_premise"}}
        try:
            verify_reference(nid, node, reference, [proposed], labels, premises, view)
        except ContractError:
            continue
        row.pop("local_step")
        row.pop("local_premise")
        changes.append({"node": nid, "target": target, "ref": reference["id"], "source": reference["source"],
                        "step": step["id"], "premise": premise["id"], **({"split_source_item": True} if split else {})})
    return changes


def normalize_bibliographic_targets(inventory, view, references):
    """Canonicalize routing fields already bound by an exact external use."""
    if not any(row["command"].startswith("cite") for row in inventory["references"]):
        return []
    nodes = {row["id"] for row in inventory["nodes"]}
    uses = index_by_id(inventory["citation_uses"])
    external = index_by_id(inventory["external_results"])
    premises = index_by_id(inventory["premises"])
    uses_per_id = Counter(row["use"] for row in inventory["references"])
    external_counts = Counter(row["id"] for row in inventory["external_results"])
    changes = []
    for nid, node, reference, registered in reference_occurrences(inventory, view, references):
        if len(registered) != 1 or not reference["command"].startswith("cite"):
            continue
        row = registered[0]
        use = uses.get(row["use"])
        source = external.get(use["external"]) if use else None
        if (not use or not source or use["node"] != nid or use["role"] != row["role"]
                or source["bibliographic_key"] != reference["target"]):
            continue
        bounds = span_binding(use["source"], view)
        if not (bounds["file"] == reference["source"]["file"] and bounds["start_offset"] <= reference["start_offset"]
                and reference["end_offset"] <= bounds["end_offset"]):
            continue
        changed = {}
        # A local node dependency can never refer to a bibliography ID.
        # Only remove a duplicate if the exact external use, context premise
        # and consuming proof step already store this complete link.
        if (row["role"] == "proof" and source["id"] not in nodes and external_counts[source["id"]] == 1
                and uses_per_id[use["id"]] == 1 and use.get("bibliographic_source") == reference["target"]
                and len(uses) == len(inventory["citation_uses"]) and len(premises) == len(inventory["premises"])):
            steps = [s for s in node["proof_steps"] if s["id"] == use.get("step")]
            if len(steps) == 1:
                consumed = steps[0]
                for pid in use.get("context", []):
                    linked = premises.get(pid)
                    if (not linked or linked["node"] != nid or linked["kind"] != "external"
                            or linked["step"] not in (None, consumed["id"]) or pid not in consumed["premises"]
                            or linked.get("dependencies", []).count(source["id"]) != 1):
                        continue
                    spans = [passage_identity(item["source"], view) for item in (linked, consumed)]
                    if all(f == reference["source"]["file"] and a <= reference["start_offset"]
                           < reference["end_offset"] <= b for f,a,b in spans):
                        linked["dependencies"].remove(source["id"])
                        changed.setdefault("external_premise_pointers", []).append({
                            "premise":pid, "step":consumed["id"], "external":source["id"]})
        if row["role"] == "background" and source["id"] not in nodes and source["id"] in node["context_dependencies"]:
            node["context_dependencies"].remove(source["id"])
            changed["context_dependency"] = source["id"]
        if row["resolved_node"] == source["id"] and row["resolved_node"] not in nodes and use["bibliographic_source"] == reference["target"]:
            changed["resolved_node"] = row["resolved_node"]
            row["resolved_node"] = None
        step = next((step for step in node["proof_steps"] if step["id"] == row.get("local_step")), None)
        premise = premises.get(row.get("local_premise"))
        # A citation use already owns its consuming step. A second pointer
        # without a premise is not an internal formula cross-reference.
        if (step and row["resolved_node"] is None and "local_premise" not in row
                and use.get("step") == step["id"]):
            changed["local_step"] = row.pop("local_step")
        if (row["resolved_node"] is None and row["role"] == "proof" and step and premise
                and use["step"] == step["id"] == premise["step"]
                and premise["node"] == nid and premise["kind"] == "external"
                and premise["id"] in step["premises"]
                and passage_identity(premise["source"], view) ==
                    (reference["source"]["file"], reference["start_offset"], reference["end_offset"])):
            changed.update(local_step=row.pop("local_step"), local_premise=row.pop("local_premise"))
        if changed:
            changes.append({"node": nid, "external": source["id"], "use": use["id"], "ref": reference["id"],
                            "source": reference["source"], "redundant_fields": changed})
    return changes


def verify_references(inventory, view, references, *, problems=None):
    audited = []
    nodes = index_by_id(inventory["nodes"])
    matches = {}
    labels = {node["tex_label"]: node["id"] for node in inventory["nodes"] if node["tex_label"]}
    premises = index_by_id(inventory.get("premises", []))
    uses = index_by_id(inventory.get("citation_uses", []))
    external = index_by_id(inventory.get("external_results", []))
    consumed = {}
    for nid, node, candidate, registered in reference_occurrences(inventory, view, references):
        try:
            for row in registered:
                matches.setdefault(id(row), set()).add(candidate["id"])
            evidence = verify_reference(nid, node, candidate, registered, labels, premises, view, nodes=nodes)
            if candidate["command"].startswith("cite"):
                row = registered[0]
                use = uses.get(row["use"])
                expected_role = "background" if row["role"] == "background" else "proof"
                require(use and use["node"] == nid and use["role"] == expected_role and
                        external.get(use["external"], {}).get("bibliographic_key") == candidate["target"],
                        nid + ": bind the exact citation key, node and role to its own occurrence.")
                span = span_binding(use["source"], view)
                require(span["file"] == candidate["source"]["file"]
                        and span["start_offset"] <= candidate["start_offset"] < candidate["end_offset"] <= span["end_offset"],
                        nid + ": the citation use is bound to a different source passage.")
                require(consumed.setdefault(use["id"], candidate["id"]) == candidate["id"],
                        nid + ": distinct citation occurrences cannot share one use ID.")
            audited.append(evidence)
        except ContractError as error:
            if problems is None:
                raise
            problems.append({"node": nid, "id": candidate["id"], "target": candidate["target"],
                             "source": candidate["source"], "error": str(error)})
    require(all(len(matches.get(id(row), ())) == 1 for row in inventory["references"] if "label_owner" in row),
            "An embedded input must identify exactly one occurrence in the consumer's original source.")
    for gap in _registration_gaps(inventory, matches):
        if problems is None:
            raise ContractError(f"{gap['node']} {gap['target']}: {gap['error']}")
        problems.append(gap)
    return audited


def residual_source(root, inventory, designated_pdf=None):
    """Unbound conventions/macros conservatively invalidate semantic reuse."""
    spans = [span for node in inventory["nodes"] for span in
             [node["source"], *([node.get("proof_source")] if node.get("proof_source") else []),
              *[row["span"] for row in node.get("sources", [])], *[row["source"] for row in node["proof_steps"]]]]
    residual = {}
    for name, binding in tree_manifest(root).items():
        if name == designated_pdf:
            continue
        if name.endswith(".tex"):
            text = inside(root, name).read_text()
            for excerpt in sorted({span["excerpt"] for span in spans if span["file"] == name}, key=len, reverse=True):
                text = text.replace(excerpt, "")
            residual[name] = re.sub(r"\s+", "", text)
        elif not name.endswith(".bib"):
            residual[name] = binding["sha256"]
    return residual


def source_context_changed(old_root, before, new_root, after, old_pdf=None, new_pdf=None):
    # Different registration windows do not change identical manuscript bytes.
    # For real source edits, unregistered notation/macros still invalidate reuse.
    if tree_manifest(old_root) == tree_manifest(new_root):
        return False
    return residual_source(old_root, before, old_pdf) != residual_source(new_root, after, new_pdf)
