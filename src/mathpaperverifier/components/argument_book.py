"""A navigable source reading derived from the existing, complete evidence packet."""
from collections import defaultdict
import json

from ..core.contracts import digest, require, write_json
from ..core.files import inside, file_sha256
from ..core.source import passage_identity
from . import graph_delta, reading_tables

FILE = "argument-book.jsonl"


def instructions(text):
    return text.replace("Start with graph-brief.jsonl and review-brief.json.",
        "Start with argument-book.jsonl and review-brief.json. Its first line locates each argument, common evidence and source blocks. "
        "Read each card together with its linked premises, changes, original passages and every objection. "
        "Grouping is navigation only. Decide ownership and mathematical relationships independently. "
        "Use graph-brief.jsonl, graph-context-brief.jsonl and review-map.jsonl as fallback copies only.").replace(
        "Use source-round.json for the current checklist in manuscript order.",
        "Use source-round.json for open sections, owner guards and the fallback line index.")


def blocks(passages, view):
    """Unite overlapping source intervals, retaining an exact slice for every passage."""
    spans = sorted((*passage_identity(span, view), key) for key, span in passages.items())
    merged = []
    for file, start, end, key in spans:
        if not merged or merged[-1][0] != file or merged[-1][2] < start:
            merged.append([file, start, end, []])
        block = merged[-1]
        block[2] = max(end, block[2])
        block[3].append([key, start-block[1], end-block[1], passages[key]["start_line"], passages[key]["end_line"]])
    current = None
    for file, start, end, pieces in merged:
        if file != current:
            current = file
            source = inside(view, file).read_text()
        excerpt = source[start:end]
        require(all(excerpt[a:b] == passages[k]["excerpt"] for k,a,b,*_ in pieces),
                "Source slices must reproduce every original excerpt exactly.")
        yield {"file": file, "offset": start, "passages": pieces, "text": excerpt}


CENSUS_FILE = "census-occurrences.json"


def census_index(inputs, view):
    """Full source-census positions only. No reasons, assignments or decisions."""
    from ..core.policy import data
    rows=[]
    for i,r in enumerate(data(inputs,"independent_inventory").get("references",[]),1):
        src=r["source"]
        file,start,end=passage_identity(src,view)
        rows.append(dict(number=i,file=file,first=src["start_line"],last=src["end_line"],
                         start=start,end=end,target=r["target"],role=r["role"]))
    return rows


def exact_census_links(inputs, owners, view, assigned=(), *, index=None):
    """Show exact off-card matches for local internal references, never a prior verdict."""
    from ..core.policy import data

    if not owners or "independent_inventory" not in inputs:
        return []
    by_site=defaultdict(list)
    for r in census_index(inputs,view) if index is None else index:
        by_site[r["target"],(r["file"],r["start"],r["end"])].append((r["number"],r["role"]))
    result=[]
    for row in data(inputs,"inventory_checks").get("cross_references",[]):
        c=row["candidate"]
        if row["node"] not in owners or c["command"].startswith("cite"):
            continue
        at=c["source"]
        matches=by_site.get((c["target"],passage_identity(at,view)),[])
        if len(matches)==1 and "census-reference:"+str(matches[0][0]) not in assigned:
            result.append([row["node"],c["id"],*matches[0]])
    return sorted(result)


def write(work, packet, view, *, inputs=None):
    """Keep all brief fields. A row without unique placement stays in common evidence."""
    def lines(name):
        return [json.loads(line) for line in inside(work, name).read_text(encoding="utf-8").splitlines()]

    brief = lines("graph-brief.jsonl")
    lookup = lines("review-map.jsonl")
    raw = lines("graph-review-passages.jsonl")
    passages = {r["passage"]: {k:v for k,v in r.items() if k!="passage"} for r in raw}
    count = brief[0]["rows"]
    rows = {r[0]: r for r in brief[1:count+1]}
    require(digest([dict(id=i,item=item,aspect=a) for i,item,a in rows.values()]) == packet["checklist_sha256"]
            and len(rows) == count and [r[:3] for r in lookup[:count]] == list(rows.values()),
            "Reading map differs from the assigned checklist.")
    card_of = {i: n for n,c in enumerate(packet["cards"]) for i in c["ids"]}
    require(card_of.keys() == rows.keys(), "Incomplete argument book.")
    by_item = {r[1]: card_of[i] for i,r in rows.items()}
    by_owner = {c["anchor"][1]: n for n,c in enumerate(packet["cards"]) if c["anchor"][0] == "registry"}
    observation = {}
    for row in brief[count+1:]:
        if "independent_nodes" in row:
            node = row["independent_nodes"]
            names = [node["id"]] + [node["id"]+"/"+kind+":"+v["id"]
                for kind,field in (("clause","clauses"),("step","proof_steps"),("risk","risks"))
                for v in node.get(field, [])]
            cards = {by_item["census:"+name] for name in names if "census:"+name in by_item}
            if len(cards) == 1:
                observation[node["id"]] = next(iter(cards))
    common, evidence = [], defaultdict(list)
    for entry in brief[count+1:]:
        key, row = next(iter(entry.items()))
        if key in passages:
            continue
        n = None
        if isinstance(row, dict):
            if key in ("assigned_nodes","reference_context"):
                n = by_owner.get(row["id"])
            elif key in ("citation_uses","premises","premise_origin_bindings","cross_references","comparison_hints"):
                n = by_owner.get(row.get("node"))
            elif key == "independent_nodes":
                n = observation.get(row["id"])
            elif key == "independent_references":
                n = by_item.get(row["id"])
            elif key == "independent_sections":
                n = by_item.get("census-section:" + row["id"])
        (common if n is None else evidence[n]).append(entry)
    mandatory = {r[0] for r in lookup[:count] if len(r)>3 and r[3]=="!"}
    for row in lookup[count:]:
        n = by_owner.get(row[2])
        (common if n is None else evidence[n]).append(row)
    context_lines = {}
    change_lines, adverse_lines, path_lines = {}, {}, {}
    if packet["context_sha256"]:
        for entry in lines(graph_delta.BRIEF):
            if "adverse" in entry:
                adverse_lines[entry["adverse"]] = len(common)+2
            if "path" in entry:
                path_lines[entry["path"]] = [len(common)+2, *(adverse_lines[i] for i in entry["adverse_ids"])]
            if "change" in entry:
                change_lines[entry["change"]] = len(common)+2
            # The group can cover hundreds of IDs. Store the common
            # objection once and place prior witnesses on their own card.
            linked = [change_lines[x["statement_change"]] for x in entry.get("changes",[])]
            if entry.get("consequence"):
                linked.extend(path_lines[entry["consequence"]["path"]])
            by_card = defaultdict(list)
            for item in entry.pop("items", []):
                require(item[0] not in context_lines,"Duplicate earlier judgment.")
                context_lines[item[0]] = (len(common)+2,*linked)
                match = item[3]
                if match and match["reason"] == item[2]:
                    item[3] = {**match, "reason": {"same_as": "earlier reason on this ID"}}
                by_card[card_of[item[0]]].append(item)
            for n,items in by_card.items():
                evidence[n].append({"earlier_group":entry["group"],"items":items})
            for field in ("alternative_support","local_reviews","reopened_roles"):
                details = defaultdict(list)
                for row in entry.pop(field,[]):
                    require(row[0] in context_lines,"Missing earlier judgment.")
                    details[card_of[row[0]]].append(row)
                for n,part in details.items():
                    evidence[n].append({"earlier_group":entry["group"],field:part})
            common.append(entry)
    header = {"argument_sha256":packet["sha256"], "checklist_sha256":packet["checklist_sha256"],
              "guide":"One-based inclusive line ranges. Read common evidence too. Each argument starts with "
                      "[id,item,aspect] (! mandatory). Units are optional joint questions, not matches. "
                      "owner rows give the local check order. P references use [id,start,end,firstLine,lastLine] "
                      "with zero-based, end-exclusive character slices of text. Use r.passage(id) for submission.",
              "cards":[], "common":[2,len(common)+1] if common else []}
    auxiliary={}
    if inputs is not None:
        from .source_arguments import reader_focus
        from .argument_questions import PROMPTS
        owners = {r["assigned_nodes"]["id"] for r in brief[count+1:] if "assigned_nodes" in r}
        focus = reader_focus(inputs, owners, view)
        sites=census_index(inputs,view) if "independent_inventory" in inputs else []
        if sites:
            write_json(work/CENSUS_FILE,sites)
            auxiliary["census_sha256"]=file_sha256(work/CENSUS_FILE)
        links=exact_census_links(inputs,owners | {r["reference_context"]["id"] for r in brief[count+1:]
                                if "reference_context" in r},view,by_item,index=sites)
        if links:
            header["outside_local_census"] = links
        if focus:
            header["prompts"] = {k:PROMPTS[k] for k in sorted({q["rule"] for v in focus.values() for q in v})}
            header["focus"] = {by_owner[k]+1:[[q["rule"],q["step"],q["file"],*q["lines"],*q.get("compare",[])]
                                              for q in v] for k,v in focus.items() if k in by_owner}
    result = [header, *common]
    problems = defaultdict(list)
    for p in packet.get("problems",[]):
        problems[p["card"]].append({k:v for k,v in p.items() if k!="card"})
    cases = defaultdict(list)
    for case in packet.get("cases", []):
        # The source card already contains the roles, target names and every
        # statement. Keep just the eligible IDs and exact occurrence pairs.
        cases[case["card"]].append([case["case"], case["group"], case["registry"], case["links"],
                                   [ids for ids, _, _ in case["references"]]])
    for n, card in enumerate(packet["cards"]):
        start = len(result)+1
        checks = [rows[i]+(["!"] if i in mandatory else []) for i in card["ids"]]
        result.append({"argument":n+1, "anchor":card["anchor"], "questions":checks,
                       **({"cases":cases[n+1]} if cases[n+1] else {}),
                       **({"problems":problems[n+1]} if problems[n+1] else {}),
                       "context_lines":sorted({line for i in card["ids"] for line in context_lines.get(i,())}),
                       "units":[packet["units"][i-1] for i in card["units"]]})
        result.extend(evidence[n])
        header["cards"].append([start, len(result)])
    header["sources"] = []
    source_lines = {}
    for block in blocks(passages, view):
        line = len(result)+1
        result.append(block)
        source_lines.update({p[0]:line for p in block["passages"]})
        header["sources"].append([line, block["file"], block["passages"][0][3], max(p[-1] for p in block["passages"])])
    def references(value):
        if isinstance(value, dict):
            for v in value.values():
                yield from references(v)
        elif isinstance(value, list):
            for v in value:
                yield from references(v)
        elif isinstance(value, str) and value in source_lines:
            yield source_lines[value]
    # Ownership can differ from consumption. A premise or its origin may sit
    # on a different card. Supply the same record at its first actual use.
    inputs = defaultdict(set)
    for line,entry in enumerate(result[1:],2):
        if isinstance(entry,dict):
            if p := entry.get("premises"):
                inputs[p["id"]].add(line)
            elif origin := entry.get("premise_origin_bindings"):
                inputs[origin["premise"]].add(line)
    for start, end in header["cards"]:
        linked = set()
        for row in result[start:end]:
            if not isinstance(row,dict):
                continue
            owner = row.get("assigned_nodes") or row.get("reference_context") or {}
            for step in owner.get("proof_steps",[]):
                for name in step.get("premises",[]):
                    linked.update(inputs[name])
            for name in row.get("citation_uses",{}).get("context",[]):
                linked.update(inputs[name])
            if name := row.get("cross_references",{}).get("resolution",{}).get("local_premise"):
                linked.update(inputs[name])
        linked.difference_update(range(start,end+1))
        if linked:
            result[start-1]["premise_lines"] = sorted(linked)
        result[start-1]["source_lines"] = sorted(set(references(result[start:end]+[result[i-1] for i in linked])))
    prior = []
    if digest([])!=packet["prior_sha256"]:
        prior = json.loads(inside(work,"prior-graph-findings.json").read_text())
        require(digest(prior)==packet["prior_sha256"],"The earlier objections changed.")
    result = reading_tables.compact(result, prior)
    order = reading_tables.reading_order(result)
    # The read plan is derived from the book, so bind both in the same file.
    result[0]["once"] = order
    with (work/FILE).open("w", encoding="utf-8") as out:
        for row in result:
            out.write(json.dumps(row, ensure_ascii=False, separators=(",",":"))+"\n")
    return {**auxiliary, "file":FILE, "sha256":file_sha256(work/FILE), "arguments":len(header["cards"]),
            "checks":count, "passages":len(raw), "source_blocks":len(header["sources"])}


def source_guide():
    """Only for ordinary, independently assigned read-only source readers."""
    return """
Read argument-book.jsonl once, including common evidence. Use graph-review-passages.jsonl for exact
excerpts and graph-review-evidence.json, inputs.inventory.result_file and the whole manuscript for context.
Check the registered items, claims, locations, goals, proof coverage, all direct and indirect edges, roles,
premise consumption and every scope discrepancy. For each shared proof passage check each reading at each
use with its actual available premises. Flag incompatible accounts of the same inference. Distinct justified
applications may coexist. For embedded inputs distinguish the cited item, internal construction and actual
dependency. Verify the use and defining passage of each premise_origin_bindings pair. Independently match
or justify excluding each assigned observation. Enclosures and comparison hints cannot decide a match.
Verify pdf_anchors against rendered pages, including continuations. Raw inventory pages are start pointers.
Inspect unresolved anchors yourself. For an incorrect or missing locator return a separate source finding
with pdf_locator_parts and pdf_locator_ranges (file,start_page,end_page) for the exact registered span.
Use the entire proof span, separating different statement/proof excerpts even on one line. Report missing
content separately. For any defect return needs_revision with exact owner, source, applicable step, clause,
premise, use or certificate, mathematical grounds, hypotheses, place of consumption and required correction.
Report omissions even outside your assignment, uncertainties and all distinct errors, each once with all uses.
Another worker edits. Never anticipate Lean or proof-route decisions. Keep proof_assessments and repair_decisions empty."""


def response_instructions(delta):
    text = """
Use mpv_review.py or the compact fields in review-brief.json. Decide each assigned ID exactly once with
specific evidence. Use graph_review_preflight on candidate JSON even for needs_revision. Fix mechanical
errors here. Check local IDs, certificate ownership and verdict. Missing goals need located findings,
never borrowed checks. Reassess already_verified against the physical pages. Full wire forms, assignment
and evidence remain available in the schema, graph-assignment.json and graph-brief.jsonl."""
    if delta:
        text += """
Read earlier_group with linked context_lines. Compare every named objection, change, exclusion and upstream
claim once, reopen disputed sections in full and explain each effect against the current source, original
reason and exact witness. A new premise need not preserve a conclusion. Reaffirm only unchanged decisions
and valid evidence. For alternative_support compare both selections and choose explicitly even if unchanged.
Use full individual answers for any changed decision, new match, different effect, uncertainty or exception."""
    return text
