"""Optional stdlib transport for one independent source-review worker.

The controller never imports a worker's output as code. It reads only the
ordinary review JSON, rechecks its exact assignment and binds its session.
"""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import json
import subprocess


_BASIC_GUIDE = """Use the bundled Python helper to avoid writing serialization code. Save a small script here:
from mpv_review import Review
r=Review()
r.check(i,decision,reason) # a non-census checklist row
r.match(i,decision,reason,node,checks,why=None) # census: only. Explicit None for exclusion, [] if no local checks
r.find(id,node,claim,source,step=None,component=None,**fields) # source is 'P001' or exact source object
r.locator(id,node,claim,source,part,file,first,last) # only for a page issue. part is statement or proof
r.save(verdict,reason) # writes candidate.json and runs graph_review_preflight
Every coverage judgment, including an abstract or bibliography, checks whether the material was accounted for.
If justified, name the evidence even when a section just summarizes another result. Use an adverse or unresolved
decision when coverage is in doubt. not_applicable cannot pass a mandatory coverage check.
Read review-map.jsonl once for row numbers, observation claims, passages, mandatory flags (!) and local check names.
In match(), node can be the exact ID or the integer owner number from this map. checks are literal IDs or integer
positions within that owner's check list, starting at 1. r.passage('P001') returns the exact source object
with its relative offsets. The hashes and absolute positions in the lookup table are diagnostic metadata.
Use passage() to avoid copying audit metadata into findings.
Use source-round.json when present to visit the IDs by location. For a proof_step issue state the actual step
and exact passage. Keep a section gap tied to an objection at its own source, not a bare section heading.
For section objections, context changes or contested references r.context(group,reason,[(i,decision),...]) makes a new decision on
each listed ID. Read every named objection. Explain its impact on the current source and each affected role.
For sections reopen the full disputed sections, including unchanged passages. Use separate evidence when effects differ.
For local_reviews give a fresh judgment per ID via r.context(...,local={i:([all objection IDs in
the group's printed order],local_reason)}). Recheck the owner's actual use. Use ordinary full rows
for new support, uncertainty or disagreement. Never copy a disputed decision.
For reopened_roles read census_rereading. Include roles={i:([the listed reference IDs],effect_on_use)}
in r.context for each such ID. A changed support context requires both an independent new judgment and
an explicit witness for alternative_support. All three supplements can be supplied in the same call.
Use the precise changed context and previous rationale to decide whether confirmation is justified. You can also
write ordinary JSON. Decide every match, reason and exclusion yourself. The map supplies
navigation only. Verify the underlying passages, mathematical scope and dependencies in the full evidence."""

GUIDE = _BASIC_GUIDE + """
For proposed corrections, pass edits=(...) to r.find and use passage() for sources.
For each edit, locate its actual consuming step and source. Separate edits at different steps. A proof-step
check needs its exact step ID. Do not duplicate the original passage as a supporting source. Check edit_preview
for inapplicable operations before submission. Correct a mechanical mismatch only if the original source
supports the change. Preserve every substantive objection even when it needs an author decision."""


_BOOK_GUIDE = """Use the bundled helper in a local script or submit equivalent JSON.
from mpv_review import Review
r=Review()
r.check(i,decision,reason) # non-census row
r.match(i,decision,reason,node,checks,why=None) # census: observation. None for exclusion, [] if no checks
r.find(id,node,claim,source,step=None,component=None,**fields) # P001 or r.passage('P001'), exact proof step
r.locator(id,node,claim,source,part,file,first,last) # page issue, part statement or proof
r.save(verdict,reason) # writes candidate.json and runs graph_review_preflight
Use the inline book once. For a missing book print each page of r.pages() including continuations.
For lookups use r.reading(first,last) or r.revisit() for card, change group, prior line, IDs and extra duties.
A null prior requires fresh reading. No previous judgment settles a change. Owner and check names or one-based numbers work. @N.K is check K of owner N only.
Verify every premise, origin, supporting source, summary and exclusion against the manuscript. For all
coverage (even abstract and bibliography) establish accounting or report doubts. ! means mandatory,
never not_applicable. Locate section gaps at the exact disputed passage.
independent_references is local. outside_local_census gives [node,occurrence,census number,role] for
additional exact internal matches. Before alleging omission use r.census_at(file,line,target) and
compare exact positions. Pointers do not establish use. Header focus maps cards to [prompt,step,file,
first,last,...related IDs]. Check missing premises and outputs even without prompts. Neither prompts nor
repeated wording assign permissions, roles, decisions or ownership. Read prior-graph-findings.json if present.
Prefer one explicit argument for positively checked consequences sharing owner, reasoning and impact.
cases=[case,change group or null,registry IDs,observation IDs,reference ID lists].
r.justify(case,owner,decision,reason,parts,group=None) takes an explicit subset. Include (id,ground),
(id,checks,ground[,mapping]) or ([ids],target,role,ground[,second]) per consequence. Check both
reference records and include the dependency judgment. A list of standalone facts as reason allows
a 1-based fact number as ground. For changes supply group, re-evaluate each use and keep exact witnesses.
Smaller alternatives with exact printed IDs in order:
r.problem(problem,owner,decision,reason,parts) # complete registry and observation list as above
r.occurrence(unit,ids,decision,target,role,reason) # affirm both records of one occurrence
r.correspond(unit,decision,owner,reason,links) # (id,checks,evidence) per clause or inference
r.effect(unit,ids,decision,group,reason) # explain change and objections against every earlier witness
Explicitly choose each witness and justify each consequence. No default members, votes or duplicate IDs.
Split for risks, scope, disputed uses, uncertainty, dissent, different effects, exclusions or changed links.
Use full individual rows where necessary and preserve every finding."""


def guide_for(read_only, arguments=False, *, changes=True, paths=False):
    guide = _BOOK_GUIDE if arguments else _BASIC_GUIDE
    if arguments and changes:
        guide += """
Use r.context(group,reason,[(i,decision),...]) only for a shared effect after re-reading the current
evidence. Include local={i:([all objection IDs in displayed order],local_reason)} for local_reviews,
roles={i:([all reference IDs],effect_on_use)} for reopened_roles and witnesses for alternative_support.
Combine supplements in one call as needed. Never copy disputed answers.
For unchanged section-only items, r.reconcile(group,common_reason,parts) takes
[(card,ids,decision,local_reason),...]. Re-read every objection and give each card's exact effect."""
    if paths:
        guide += """
For several groups on one path, use r.route(owner,path,roots,adverse,objections,reason,parts)
with one shared argument and parts=[(group,ids,decision,local_effect),...]. Keep each effect specific.
For consequence groups use r.consequence(group,owner,path,roots,adverse,objections,ids,decision,reason).
Name the printed path number, ordered root names, adverse IDs, objection IDs and every checklist ID in order.
Read the disputed sections and both path graphs. Check each local witness against the changed assumptions,
including any unregistered links. Explain the common effect on this consumer and all listed uses once.
If the effect differs, use full individual answers for the group. independent_read has no prior verdict."""
    if read_only:
        guide += "\nGive each defect's exact argument and source location. Leave registry_edits empty."
    else:
        guide += GUIDE[len(_BASIC_GUIDE):]
    guide += """
One script can submit all rows. After any grouped decisions, use r.remaining(rows) before r.save().
Each row is (id,decision,reason) or, for review-brief.match_ids, (id,decision,reason,node,checks,why).
Use None for why only if the same reason establishes the match. Use r.focus(2,5) for open rows
with their indexed TeX excerpts once per passage, or r.lookup(2,5) for just the open
rows and r.binding['checks_by_node'][owner] for local IDs. Errors are reported together before
any individual row is consumed. Keep every objection. Read the helper or full schema only if needed."""
    return guide


def submission_span(indexed):
    """Project an indexed passage into SPAN. Keep relative offsets and every original character.

    The immutable source table still carries audit fields. Unknown fields
    remain visible to the schema validator. Do not normalize freehand data.
    """
    metadata = {"source_sha256", "excerpt_sha256", "start_offset", "end_offset"}
    return {k: v for k, v in indexed.items() if k not in metadata}


def _read(root, name):
    return json.loads((root / name).read_text(encoding="utf-8"))


def _lines(root, name):
    with (root / name).open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def navigation(root, index):
    """Keep the checklist small. No matched owner or decision is suggested."""
    binding = _read(root, "census-matching.json")
    evidence = _read(root, "graph-review-evidence.json")
    observations = {}
    for node in evidence.get("independent_nodes", []):
        observations[node["id"]] = node
        for kind, key in (("clause", "clauses"), ("step", "proof_steps"), ("risk", "risks")):
            observations.update({node["id"] + "/" + kind + ":" + row["id"]: row for row in node.get(key, [])})
    refs = {row["id"]: row for row in evidence.get("independent_references", [])}
    owners = binding["checks_by_node"]
    relevant = set()
    rows = []
    for assigned in index["rows"]:
        item = assigned["item"]
        line = [assigned["id"], item, assigned["aspect"]]
        observation = item.removeprefix("census:")
        if item.startswith("census:") and assigned["aspect"] == "coverage":
            unit = binding["observations"][observation]
            value = observations.get(observation, {})
            relevant.update(z["node"] for z in evidence.get("census_location_candidates", {}).get(unit["node"], []))
            line.append("!" if unit["mandatory"] else "-")
        else:
            value = refs.get(item, {})
            if item in owners:
                relevant.add(item)
        if value:
            loc = value.get("source") or {}
            line += [loc.get("span") or [loc.get("file"), loc.get("start_line"), loc.get("end_line")],
                     value.get("claim", value.get("reason"))]
        rows.append(line)
    rows += [["owner", i, nid, owners[nid]] for i, nid in enumerate(sorted(owners), 1) if nid in relevant]
    # The same integer always resolves to the same owner within this task.
    with (root / "review-map.jsonl").open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


def impact_evidence(packet, findings, links, replacements):
    """Pure, deterministic encoder shared by the worker helper and controller.

    Bind new ownership on *both* ends. Changing a finding in place must also
    invalidate a prior scope response, even when the upstream names agree.
    """
    effects = {}
    def add(owner, change):
        if owner:
            effects.setdefault(owner,[]).append(json.dumps(change,sort_keys=True,ensure_ascii=False))
    for f in findings:
        add(f["node"],["finding",f])
    for vote in replacements:
        if vote["decision"] not in {"consistent","valid"}:
            add(packet["items"][vote["id"]-1]["node"],["objection",vote])
        if m := vote.get("match"):
            links = [*links,(m["observed"],m["node"])]
    for iid, node in links:
        old = packet["owners"].get(iid)
        if old != node:
            change = ["ownership",iid,old,node]
            add(old,change)
            add(node,change)
    result = {}
    for scope in packet.get("interfaces",[]):
        upstream = sorted(effects.keys() & set(scope["support"]))
        details = [[n,sorted(effects[n])] for n in upstream]
        stamp = hashlib.sha256(json.dumps(details,ensure_ascii=False).encode()).hexdigest()
        for n in scope["anchors"]:
            result[n] = {"upstream":upstream, "evidence_sha256":stamp}
    return result


def page_stamp(packet, finding):
    value = [packet["sha256"],packet["page_objections"][finding["node"]],finding]
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def local_evidence(packet, findings, replacements, matches, pages):
    """Bind all named effects, including both ends of each moved ownership."""
    owners = packet["owners"]
    moved = [(m["observed"],owners.get(m["observed"]),m["node"],m["checks"]) for m in matches
             if owners.get(m["observed"])!=m["node"]]
    result = {}
    for scope in packet.get("local_scopes",[]):
        support = set(scope["support"])
        changes = [scope["sha256"],[f for f in findings if f["node"] in support],
                   [v for v in replacements if packet["items"][v["id"]-1]["node"] in support
                    or (v.get("match") or {}).get("node") in support],
                   sorted(m for m in moved if m[1] in support or m[2] in support),
                   [p for p in pages if p["node"] in support]]
        result[scope["node"]] = hashlib.sha256(json.dumps(
            changes,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return result


def _stamp(path):
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_ctime_ns, s.st_mtime_ns, s.st_size


class Review:
    def __init__(self):
        self.root = Path(__file__).resolve().parent
        self.request = _read(self.root, "request.json")
        if self.request["task"]["role"] != "graph_review":
            raise ValueError("Use this helper only for a source review.")
        index = _read(self.root, "review-index.json")
        self.rows = {row["id"]: row for row in index["rows"]}
        self.adjudication = None
        if sha := self.request["task"].get("options", {}).get("adjudication_scope_sha256"):
            self.adjudication = dict(sha256=sha, affirm=[], replace=[])
            self.prior = {r["id"]:r for r in _read(self.root,"graph-adjudication.json")["items"]}
        self.binding = _read(self.root, "census-matching.json")
        self.map_path = self.root / "review-map.jsonl"
        self.map_stamp = _stamp(self.map_path)
        self.names, self.indexed = {}, {}
        for row in _lines(self.root, "review-map.jsonl"):
            if row[0] == "owner":
                self.names[row[1]] = row[2]
            elif row[0] in self.indexed:
                raise ValueError("Duplicate review map row.")
            else:
                self.indexed[row[0]] = row
        self.passages = {p["passage"]: submission_span({k: v for k, v in p.items() if k != "passage"})
                         for p in _lines(self.root, "graph-review-passages.jsonl")}
        self.data = dict(checklist_sha256=index["sha256"], checks=[], census_matches=[], findings=[],
                         proof_assessments=[], repair_decisions=[])

    def _fixed(self, name):
        # Immutable input only. A changed file must never resolve through the saved table.
        stamp = _stamp(self.root/name)
        cache = self.__dict__.setdefault("_tables", {})
        if name not in cache:
            cache[name] = (stamp, _read(self.root,name))
        elif cache[name][0]!=stamp:
            raise ValueError("Assigned table changed during review: "+name)
        return cache[name][1]

    def census_at(self, file, line, target=None, *, last=None):
        """Return possible matches from the entire frozen reference census."""
        expected=self.request.get("argument_book",{}).get("census_sha256")
        if not expected:
            raise ValueError("No full census index supplied. Do not infer an omission.")
        if last is None:
            last=line
        if type(line) is not int or type(last) is not int or not 1<=line<=last:
            raise ValueError("Select a positive line interval.")
        raw=(self.root/"census-occurrences.json").read_bytes()
        if hashlib.sha256(raw).hexdigest()!=expected:
            raise ValueError("The independent census index changed.")
        return [r for r in json.loads(raw) if r["file"]==file and r["last"]>=line and r["first"]<=last
                and (target is None or r["target"]==target)]

    def revisit(self, first=1, last=None):
        """List shared changes once and the exact affected IDs within a card interval."""
        lines=list(_lines(self.root,"argument-book.jsonl"))
        cards=lines[0]["cards"]
        last=len(cards) if last is None else last
        if not 1<=first<=last<=len(cards):
            raise ValueError("Select assigned argument cards.")
        grouped={}
        supplements={}
        if change:=self.request.get("graph_context_changes"):
            for group in self._fixed(change)["groups"]:
                for row in group["items"]:
                    supplements[row["id"]]=(group["group"],tuple(
                        field for field in ("owner_review","reopened_roles","alternative","consequence") if row.get(field)))
        for number,(start,end) in enumerate(cards[first-1:last],first):
            card=lines[start-1]
            previous={}
            for line in range(start+1,end+1):
                item=lines[line-1]
                if isinstance(item,dict) and "earlier_group" in item:
                    for row in item.get("items",[]):
                        previous[row[0]]=(item["earlier_group"],line)
            for q in card["questions"]:
                group,line=previous.get(q[0],(None,None))
                assigned,extra=supplements.get(q[0],(None,()))
                if group!=assigned or q[0] not in self.rows:
                    raise ValueError("Reopen the assigned evidence for this change.")
                key=(number,group,line,extra)
                grouped.setdefault(key,[]).append(q[0])
        return [{"card":n,"group":g,"prior_line":line,"ids":ids,"requires":list(extra)}
                for (n,g,line,extra),ids in grouped.items()]

    def reading(self, first, last):
        lines = list(_lines(self.root, "argument-book.jsonl"))
        cards = lines[0]["cards"]
        if not 1 <= first <= last <= len(cards):
            raise ValueError("Select a closed interval of assigned arguments.")
        chosen = set()
        for start, end in cards[first-1:last]:
            chosen.update(range(start, end+1))
            chosen.update(lines[start-1]["source_lines"])
            chosen.update(lines[start-1]["context_lines"])
            chosen.update(lines[start-1].get("premise_lines",[]))
        if "columns" in lines[0] or "wording" in lines[0]:
            def refs(v):
                if isinstance(v,dict):
                    if set(v)=={"source_slice"}:
                        yield v["source_slice"][0]
                    elif set(v)=={"same_text"} or set(v)=={"same_objections"}:
                        yield next(iter(v.values()))
                    else:
                        for x in v.values():
                            yield from refs(x)
                elif isinstance(v,list):
                    for x in v:
                        yield from refs(x)
            chosen.update({w for i in chosen for w in refs(lines[i-1])})
        return "\n".join(json.dumps(lines[i-1], ensure_ascii=False, separators=(",", ":")) for i in sorted(chosen))

    def pages(self, limit=12000):
        """One pass. Each page is bounded in UTF-8 bytes, including the line numbers."""
        if type(limit)!=int or limit<256:
            raise ValueError("A reading page needs at least 256 bytes.")
        text = self.once()
        pages, page, size = [], [], 0
        for line in text.splitlines(keepends=True):
            width = len(line.encode())
            if size and size+width>limit:
                pages.append("".join(page))
                page, size = [], 0
            if width>limit:
                for char in line:
                    width = len(char.encode())
                    if size+width>limit:
                        pages.append("".join(page))
                        page, size = [], 0
                    page.append(char)
                    size+=width
            else:
                page.append(line)
                size+=width
        if page:
            pages.append("".join(page))
        return pages

    def once(self, first=0, last=None):
        """Use nonoverlapping ranges in order. Line numbers are stable across Python processes."""
        lines = (self.root/"argument-book.jsonl").read_text(encoding="utf-8").split("\n")
        chunks = json.loads(lines[0])["once"]
        if last is None:
            last = len(chunks)-1
        if not 0 <= first <= last < len(chunks):
            raise ValueError("Read common evidence (0) then the assigned argument numbers.")
        return "\n".join(f"{i} {lines[i-1]}" for chunk in chunks[first:last+1] for i in chunk)

    def passage(self, key):
        return dict(self.passages[key])

    def _consume(self, i, *, match=None):
        if type(i) is not int or i not in self.rows:
            raise ValueError(f"Unknown or duplicate checklist number {i}")
        row = self.rows[i]
        if match is not None and match != (row["aspect"] == "coverage" and row["item"].startswith("census:")):
            raise ValueError(f"Use match() only for census: observations. See row {i}.")
        del self.rows[i]

    def check(self, i, decision, reason):
        self._consume(i, match=False)
        self.data["checks"].append([i, decision, reason])

    def lookup(self, *ids):
        """A bounded ID lookup; never guess the owner, witness or verdict."""
        if not ids or any(type(i) is not int or i not in self.rows for i in ids):
            raise ValueError("Select existing unanswered checklist IDs.")
        if _stamp(self.map_path) != self.map_stamp:
            raise ValueError("Review map changed after assignment.")
        selected = self.indexed
        for i in ids:
            if i not in selected or selected[i][1:3] != [self.rows[i]["item"], self.rows[i]["aspect"]]:
                raise ValueError(f"Review map and assignment disagree on ID {i}.")
        from copy import deepcopy
        return [deepcopy(selected[i]) for i in ids]

    def focus(self, *ids):
        """Read indexed excerpts once, retaining every distinct question and use."""
        rows = self.lookup(*ids)
        excerpts = {}
        for row in rows:
            loc = 4 if row[1].startswith("census:") and row[2]=="coverage" else 3
            if len(row) <= loc or not isinstance(row[loc], str):
                continue
            key = row[loc].split(" ",1)[0]
            if key in self.passages:
                excerpts[key] = self.passages[key]["excerpt"]
        return {"rows":rows, "passages":excerpts}

    def remaining(self, rows):
        """Validate all remaining explicit answers without changing prior groups on error."""
        from copy import copy
        draft = copy(self)
        draft.rows = dict(self.rows)
        draft.data = {"checks":[], "census_matches":[]}
        errors = []
        decisions = self._fixed("review-brief.json")["indexed_reply_fields"]["checks"][0][1]
        for number, row in enumerate(rows, 1):
            try:
                if not isinstance(row, (list,tuple)) or len(row) not in (3,6):
                    raise ValueError("Expected 3 fields or 6 for a census observation.")
                i, decision, reason = row[:3]
                if type(i) is not int or i not in draft.rows:
                    raise ValueError(f"Duplicate, already answered or unknown ID {i!r}.")
                if decision not in decisions or not isinstance(reason,str) or not reason.strip():
                    raise ValueError(f"ID {i} needs an allowed decision and a specific reason.")
                if len(row) == 3:
                    draft.check(*row)
                else:
                    node, checks, why = row[3:]
                    if (node is not None and type(node) not in (str,int)
                            or not isinstance(checks,(list,tuple))
                            or any(type(k) not in (str,int) for k in checks)
                            or why is not None and (not isinstance(why,str) or not why.strip())):
                        raise ValueError(f"ID {i} has a malformed owner, check list or match reason.")
                    draft.match(*row)
            except (KeyError, ValueError, TypeError) as exc:
                errors.append(f"row {number}: {exc}")
        if draft.rows:
            errors.append("Missing IDs " + str(sorted(draft.rows)))
        if errors:
            raise ValueError("\n".join(errors))
        for key, values in draft.data.items():
            self.data[key].extend(values)
        self.rows.clear()

    def _resolve(self, node, checks):
        if type(node) is int:
            node = self.names[node]
        values = self.binding["checks_by_node"][node] if node is not None else []
        selected = []
        for k in checks:
            if isinstance(k,str) and k.startswith("@") and k not in values:
                n,_,pos = k[1:].partition(".")
                if (not n.isdecimal() or not pos.isdecimal() or node is None
                        or self.names.get(int(n)) != node or f"@{int(n)}.{int(pos)}" != k):
                    raise ValueError("Local check alias belongs to another owner or is ambiguous.")
                k = int(pos)
            if type(k) is int:
                if not 1 <= k <= len(values):
                    raise ValueError(f"{k} is outside the local check list for {node}.")
                k = values[k-1]
            if k not in values or k in selected:
                raise ValueError(f"{k} is not a distinct check for {node}.")
            selected.append(k)
        return node, selected

    def match(self, i, decision, reason, node, checks, why=None):
        node, selected = self._resolve(node, checks)
        self._consume(i, match=True)
        self.data["census_matches"].append([i, decision, reason, node, selected, why])

    def find(self, id, node, claim, source, *, step=None, component=None, edits=(), **fields):
        row = dict(id=id, node=self.names[node] if type(node) is int else node, kind="inventory", claim=claim,
                   scope="proof_step" if step else "component" if component else "source", step=step,
                   component=component, certificate=None, use=None, contribution=None,
                   source=self.passage(source) if isinstance(source, str) else source)
        if edits:
            row["registry_edits"] = list(edits)
        row.update(fields)
        self.data["findings"].append(row)
        loc=row["source"]
        if (getattr(self,"request",{}).get("argument_book",{}).get("census_sha256")
                and isinstance(loc,dict) and {"file","start_line","end_line"}<=loc.keys()
                and (row.get("scope")=="citation" or "census" in claim.lower() or
                     "ref{" in loc.get("excerpt","") or "cite{" in loc.get("excerpt",""))):
            matches=self.census_at(loc["file"],loc["start_line"],last=loc["end_line"])
            if matches:
                print(json.dumps({"finding":id,"check_existing_census_positions":matches,
                                  "advisory_only":True},ensure_ascii=False))
        return row

    def locator(self, id, node, claim, source, part, file, first, last):
        if part not in ("statement", "proof") or type(first) is not int or type(last) is not int or not 1 <= first <= last:
            raise ValueError("Select a statement or proof and an ordered range of physical PDF pages.")
        return self.find(id, node, claim, source, pdf_locator_parts=[part], pdf_locator_ranges=[
            dict(part=part, file=file, start_page=first, end_page=last)])

    @contextmanager
    def _batch(self, reason):
        """A malformed last part must not silently consume earlier IDs."""
        if not reason.strip():
            raise ValueError("Explain the shared mathematical effect.")
        saved, rows = self.data, self.rows
        self.data, self.rows = {**saved, "context_reviews": list(saved.get("context_reviews", []))}, dict(rows)
        try:
            yield
            if len(self.rows) == len(rows):
                raise ValueError("Empty assessment.")
        except Exception:
            self.data, self.rows = saved, rows
            raise

    def route(self, owner, path, roots, adverse, objections, reason, parts):
        """One path assessment, with the precise effect on each named family."""
        with self._batch(reason):
            for group, ids, decision, effect in parts:
                if not effect.strip():
                    raise ValueError("Give local evidence for every listed family.")
                self.consequence(group, owner, path, roots, adverse, objections, ids, decision,
                                 reason.strip()+" "+effect.strip())

    def reconcile(self, group, reason, parts):
        """Reuse wording only. Emit full, fresh, individually bound context decisions."""
        changes = self._fixed(self.request["graph_context_changes"])
        unit = next((g for g in changes["groups"] if g["group"] == group), {})
        if not unit.get("sections") or not unit.get("objections") or unit["changes"] or unit.get("consequence"):
            raise ValueError("Use individual decisions for changed inputs or contested consequences.")
        cards = self._fixed("argument-review.json")["cards"]
        eligible = {r["id"]: r["previous"]["decision"] for r in unit["items"]
                    if r["guards"] == ["reconciliation"] and r["previous_binding"]
                    and r["previous_binding"] == r["current_binding"]
                    and not any(r.get(k) for k in ("alternative", "owner_review", "reopened_roles",
                                                  "consequence", "context_pair"))}
        with self._batch(reason):
            for number, ids, decision, effect in parts:
                ids = list(ids)
                if (type(number) is not int or not 1 <= number <= len(cards) or not effect.strip()
                        or decision not in ("consistent", "valid") or not set(ids) <= set(cards[number-1]["ids"])
                        or any(eligible.get(i) != decision for i in ids)):
                    raise ValueError("Select each unchanged item on one card and explain its local effect.")
                self.context(group, reason.strip()+" "+effect.strip(), [(i, decision) for i in ids])

    def consequence(self, group, owner, path, roots, adverse, objections, ids, decision, reason):
        change = self._fixed(self.request["graph_context_changes"])
        assigned = next((g for g in change["groups"] if g["group"]==group),{})
        listed = list(ids)
        if (type(path)!=int or not assigned.get("consequence") or assigned["consequence"]["path"]!=path
                or not reason.strip() or any(type(i)!=int or i not in self.rows for i in listed)
                or [v["id"] for v in assigned["items"]] != listed
                or any(v["previous"]["decision"]!=decision for v in assigned["items"])):
            raise ValueError("Use the assigned consumer group with each ID, or submit individual full rows.")
        route = change["paths"][path-1]
        detail = dict(owner=owner, path=path, roots=list(roots), adverse=list(adverse), objections=list(objections))
        if (detail["owner"]!=route["owner"] or detail["roots"]!=route["roots"]
                or detail["adverse"]!=route["adverse"]
                or detail["objections"]!=[f["id"] for f in assigned["objections"]]):
            raise ValueError("Check both paths and all reopened questions on this consumer.")
        self.data["context_sha256"] = change["sha256"]
        for i in listed:
            self._consume(i)
        self.data.setdefault("context_reviews", []).append(dict(group=group, reason=reason, consequence=detail,
            rows=[dict(id=i,decision=decision) for i in listed]))

    def context(self, group, reason, rows, *, witnesses=None, local=None, roles=None):
        change = self._fixed(self.request["graph_context_changes"])
        decisions = []
        remaining = dict(witnesses or {})
        assessments = dict(local or {})
        uses = dict(roles or {})
        assigned = next((g for g in change["groups"] if g["group"]==group),{})
        if assigned.get("consequence"):
            raise ValueError("Use r.consequence with the complete path evidence, or individual full rows.")
        candidates = {r["id"]:r for r in assigned.get("items",[])}
        rows = list(rows)
        ids = [i for i,_ in rows]
        if (not ids or len(set(ids))!=len(ids) or any(type(i)!=int or i not in candidates or i not in self.rows for i in ids)
                or {i for i in ids if candidates[i].get("reopened_roles")} != uses.keys()
                or {i for i in ids if candidates[i].get("owner_review")} != assessments.keys()):
            raise ValueError("Supply the assigned ID, objections and reopened references with their own evidence.")
        for i, decision in rows:
            entry = dict(id=i, decision=decision)
            if i in assessments:
                issues, why = assessments[i]
                entry["local"] = dict(objections=list(issues),reason=why)
                if not why.strip() or entry["local"]["objections"]!=[r["id"] for r in assigned["objections"]]:
                    raise ValueError("Read all objections in group order and explain the local effect.")
            if i in uses:
                refs, why = uses[i]
                entry["roles"] = dict(references=list(refs),reason=why)
                if not why.strip() or entry["roles"]["references"]!=candidates[i]["reopened_roles"]:
                    raise ValueError("Check the listed citation roles in order.")
            if candidates[i].get("alternative") and i not in remaining:
                raise ValueError("Compare both readings and give an explicit witness.")
            if i in remaining:
                checks, why = remaining.pop(i)
                prior = candidates[i]
                if not prior.get("witness_basis"):
                    raise ValueError("Use an individual row for a changed claim or unbound observation.")
                _, selected = self._resolve(prior["previous_match"]["node"],checks)
                entry["witness"] = dict(checks=selected,reason=why)
            decisions.append(entry)
        if remaining:
            raise ValueError("Every witness needs a decision in the same context group.")
        self.data["context_sha256"] = change["sha256"]
        for i in ids:
            self._consume(i)
        self.data.setdefault("context_reviews", []).append(dict(group=group, reason=reason, rows=decisions))

    def _joint(self, kind, unit, ids, decision, reason, **fields):
        packet = self._fixed("argument-review.json")
        query = next((u for u in packet["units"] if u["unit"] == unit), None)
        if (not query or query["kind"] != kind or ids != query["ids"] or
                decision not in ("consistent", "valid") or not reason.strip()):
            raise ValueError("Check the question, exact IDs and evidence or submit individual rows.")
        for i in ids:
            self._consume(i)
        self.data["argument_sha256"] = packet["sha256"]
        self.data.setdefault("argument_reviews", []).append(
            dict(unit=unit, ids=ids, decision=decision, reason=reason, **fields))

    def occurrence(self, unit, ids, decision, target, role, reason):
        self._joint("occurrence", unit, ids, decision, reason, target=target, role=role)

    def justify(self, case, owner, decision, reason, parts, *, group=None):
        """Name only independently verified consequences. Failed calls consume no IDs."""
        packet = self._fixed("argument-review.json")
        chosen = next((c for c in packet.get("cases",[]) if c["case"]==case),None)
        node, _ = self._resolve(owner,[])
        if (not chosen or type(case) is not int or node!=chosen["owner"] or decision not in ("consistent","valid")
                or group != chosen["group"] or (group and decision!=chosen["decision"])):
            raise ValueError("Use the assigned case, owner, context and unchanged positive decision.")
        facts = reason if isinstance(reason,list) else [reason]
        if not facts or any(not isinstance(f,str) or not f.strip() for f in facts):
            raise ValueError("State the common reasoning and its precise supporting facts.")
        def text(v):
            if type(v) is int and 1<=v<=len(facts):
                return facts[v-1]
            if isinstance(v,str) and v.strip():
                return v
            raise ValueError("Give a standalone ground or its exact fact number.")
        witnesses, ids = [], []
        for i,*details in parts:
            if isinstance(i,(tuple,list)):
                occurrence = list(i)
                if len(details) not in (3,4) or [occurrence,*details[:2]] not in chosen["references"]:
                    raise ValueError("Select the printed reference, target, and role together.")
                entry = dict(ids=occurrence,target=details[0],role=details[1],evidence=text(details[2]))
                if len(details)==4:
                    if len(i)!=2:
                        raise ValueError("No second reference.")
                    entry["second"] = text(details[3])
                ids.extend(occurrence)
            elif i in chosen["registry"] and len(details)==1:
                entry = dict(id=i,evidence=text(details[0]))
                ids.append(i)
            elif i in chosen["links"] and len(details) in (2,3):
                entry = dict(id=i,checks=self._resolve(node,details[0])[1],evidence=text(details[1]))
                if len(details)==3:
                    entry["mapping"] = text(details[2])
                ids.append(i)
            else:
                raise ValueError("Give exact IDs with their own evidence. Separate other observations.")
            witnesses.append(entry)
        if (len(witnesses)<2 or len(set(ids))!=len(ids) or any(type(i)!=int or i not in self.rows for i in ids)
                or any("ids" in w for w in witnesses) and chosen["dependencies"] not in ids):
            raise ValueError("Select distinct assigned members and the dependency judgment for reference uses.")
        for i in ids:
            self._consume(i)
        self.data["argument_sha256"] = packet["sha256"]
        self.data.setdefault("argument_reviews",[]).append(dict(case=case,ids=ids,owner=node,decision=decision,
            reason=" ".join(facts),parts=witnesses,**({"group":group} if group else {})))

    def problem(self, number, owner, decision, reason, parts):
        """Apply one explicit independent conclusion to an exact, fully witnessed problem."""
        packet = self._fixed("argument-review.json")
        plan = next((p for p in packet["problems"] if p["problem"]==number),None)
        if (not plan or decision not in ("consistent","valid") or not reason.strip() or
                [p[0] for p in parts] != plan["ids"] or any(type(i) is not int or i not in self.rows for i in plan["ids"])):
            raise ValueError("Use exact ordered, unconsumed IDs. Split dissenting or uncertain problems.")
        node, _ = self._resolve(owner,[])
        witnesses = []
        for i,*local in parts:
            if i in plan["registry"]:
                if len(local)!=1 or self.rows[i]["item"]!=node:
                    raise ValueError("Supply the local evidence for the registry owner.")
                entry = dict(id=i,evidence=local[0])
            else:
                if len(local) not in (2,3):
                    raise ValueError("Give the exact checks and evidence for this correspondence.")
                entry = dict(id=i,checks=self._resolve(node,local[0])[1],evidence=local[1])
                if len(local)==3:
                    entry["mapping"] = local[2]
            if not entry["evidence"].strip() or not entry.get("mapping","ok").strip():
                raise ValueError("Each member requires a specific explanation.")
            witnesses.append(entry)
        for i in plan["ids"]:
            self._consume(i)
        self.data["argument_sha256"] = packet["sha256"]
        self.data.setdefault("argument_reviews",[]).append(dict(problem=number,owner=node,ids=plan["ids"],
            decision=decision,reason=reason,parts=witnesses))

    def effect(self, unit, ids, decision, group, reason):
        self._joint("effect", unit, ids, decision, reason, group=group)

    def correspond(self, unit, decision, owner, reason, links):
        node, _ = self._resolve(owner, [])
        members = [dict(id=i, checks=self._resolve(node, checks)[1], evidence=evidence)
                   for i, checks, evidence in links]
        self._joint("correspondence", unit, [r["id"] for r in members], decision, reason, owner=node, links=members)

    def impact(self, confirmed, reason, *, paths=()):
        """Record only individually rechecked IDs. Never fill in missing decisions."""
        packet = self._fixed("coverage-impact.json")
        data = {"sha256":packet["sha256"],"confirmed":list(confirmed),"reason":reason}
        if paths:
            data["paths"] = [dict(owner=owner,ids=list(ids),effect=effect) for owner,ids,effect in paths]
        (self.root/"coverage-impact-answer.json").write_text(json.dumps(data), encoding="utf-8")

    def affirm(self, group, ids, reason):
        self.adjudication["affirm"].append(dict(group=group,ids=ids,reason=reason))

    def _submitted_matches(self):
        items = {r["id"]:r["item"] for r in self._fixed("review-index.json")["rows"]}
        matches = [dict(observed=items[i][7:],node=owner,checks=checks)
                   for i,_,_,owner,checks,_ in self.data["census_matches"]]
        for row in self.data.get("argument_reviews",[]):
            matches.extend(dict(observed=items[link["id"]][7:],node=row["owner"],checks=link["checks"])
                           for link in row.get("links",[]))
        return matches

    def _effects(self):
        packet = self._fixed("graph-adjudication.json")
        links = [(m["observed"],m["node"]) for m in self._submitted_matches()]
        return impact_evidence(packet,self.data["findings"],links,self.adjudication["replace"])

    def relocations(self):
        """Name moved readings, including both sets of checks. No semantic decisions."""
        packet = self._fixed("graph-adjudication.json")
        answers = self._submitted_matches()+[v["match"] for v in self.adjudication["replace"] if v["match"]]
        return {i:dict(before=packet["owners"].get(i),prior=packet["prior_goals"].get(i,[]),
                       after=m["node"],checks=m["checks"])
                for m in answers if packet["owners"].get(i:=m["observed"])!=m["node"]}

    def exposures(self):
        """List the affected prerequisites to read. Never decide their effect."""
        return {n:r["upstream"] for n,r in self._effects().items()}

    def cover(self, number, reason, *, upstream=()):
        """Assess the whole stated impact on this exact interface and its consumers."""
        row = self.prior[number]
        if not row.get("impact_scope"):
            raise ValueError("Not an assigned interface. Use affirm or reassess.")
        effects = self._effects()[number]
        if sorted(upstream)!=effects["upstream"]:
            raise ValueError(f"Revisit impact {number} against {effects['upstream']}.")
        self.adjudication.setdefault("covers",[]).append(
            dict(id=number,sha256=row["impact_scope"],reason=reason,**effects))

    def page_only(self, node, finding_id, reason):
        """Independently confirm the same typed page-only issue on the same passage."""
        packet = self._fixed("graph-adjudication.json")
        finding, = (r for r in self.data["findings"] if r["node"]==node and r["id"]==finding_id)
        self.adjudication.setdefault("pages",[]).append(
            dict(node=node,id=finding_id,reason=reason,stamp=page_stamp(packet,finding)))

    def boundary(self, node, reason, *, upstream=()):
        """Record an independent judgment on indirect links within one theorem."""
        packet = self._fixed("graph-adjudication.json")
        scope = next(s for s in packet["local_scopes"] if s["node"]==node)
        if sorted(upstream)!=scope["contested"]:
            raise ValueError(f"Check all contested inputs of {node}: {scope['contested']}")
        matches = self._submitted_matches()
        effects = local_evidence(packet,self.data["findings"],self.adjudication["replace"],matches,
                                 self.adjudication.get("pages",[]))
        self.adjudication.setdefault("boundaries",[]).append(
            dict(node=node,reason=reason,sha256=scope["sha256"],effects=effects[node],upstream=sorted(upstream)))

    def witness(self, number, checks, why):
        prior = self.prior[number]
        if not prior.get("witness_basis"):
            raise ValueError("Use an individual reassessment for an unbound observation.")
        _, selected = self._resolve(prior["match"]["node"],checks)
        self.adjudication.setdefault("witnesses",[]).append(dict(id=number,checks=selected,reason=why))

    def reassess(self, number, decision, reason, node=None, checks=None, why=None):
        old = self.prior[number]["match"]
        match = None
        if old:
            if checks is None:
                raise ValueError("Supply the complete witness or an explicit exclusion.")
            node, selected = self._resolve(node, checks)
            match = dict(observed=old["observed"], node=node, checks=selected, reason=reason if why is None else why)
        elif node is not None or checks is not None or why is not None:
            raise ValueError("Only census observations take a witness.")
        self.adjudication["replace"].append(dict(id=number,decision=decision,reason=reason,match=match))

    def save(self, verdict, reason, *, preflight=True):
        if self.rows:
            raise ValueError("Missing explicit review decisions for " + str(sorted(self.rows)))
        self.data.update(verdict=verdict, reason=reason)
        if self.adjudication is not None:
            (self.root/"graph-adjudication-decisions.json").write_text(
                json.dumps(self.adjudication, ensure_ascii=False), encoding="utf-8")
        name = "candidate.json"
        (self.root / name).write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        if preflight:
            subprocess.run([*self.request["graph_review_preflight"]["command"], name], cwd=self.root, check=True)
