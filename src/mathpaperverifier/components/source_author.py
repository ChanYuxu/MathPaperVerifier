"""Optional source drafting aid. Produces data only, never an accepted registry.

This standard-library module is copied into an individual worker's directory.
Every mathematical claim, assumption, risk and edge comes from that worker.
"""
from copy import deepcopy
from functools import wraps
from pathlib import Path
import hashlib
import json
import subprocess


USAGE = """A ready-to-use Python builder is in mpv_source.py. Prefer this to rewriting serialization helpers.
Use python3 in this directory. Save your script here so corrections are quick.
from mpv_source import Registry
r=Registry()
n=r.node(id,kind,label,at,section, main=False, printed=None, prose=None, tex=None, statement=(), proof=(), context=(), proof_at=None, proof_section=None, parent=None)
While reading, enter each assertion once. Prefer these to hand-writing parallel lists:
n.state(id,at,claim,uses=[...],defines=[...],background=[...],local=[...],via=[(target,provider)],allowed=[...])
# uses = statement including hypotheses. defines = body or construction (even inline).
# background = reading only. local = check-only aid drawn from the independent permission list allowed.
# via names a concept already supplied by a direct use or body input. Do not convert it to a direct edge.
# All lists except uses and allowed default to empty. Use classify(clause_id,uses=...,...) for an existing clause.
# Call r.roles(report,owner) and r.role_questions(report, changes_only=True) after preflight.
n.reason(id,at,claim,uses=[n.consume(item,subject,purpose,direct=[...])],allowed=[...])
# For several outputs select each premise ONCE and name its actual consumers:
# n.derive(id,at,claim,uses=[n.consume(item,subject,purpose,direct=[...],goals=["A"])],
#     outputs=[("A",at,claim,extra_allowed), ...])
# Each goal grants exactly its assigned direct inputs plus its explicit additional local permissions.
# Every output needs an explicit consumer. Use reason() for a premise-free goal. Do not add ambient edges.
# Give each actual input its local mathematical object, use and exact direct Lean inputs (or []).
# For multiple goals choose goals=[1,...] per consume. For inline n.use, purpose defaults to its claim.
# Optional through=[...] selects one-hop inputs actually used via that prior result or definition.
# For specialized checked steps call n.describe(step_id,[n.consume(existing_id,...),...]) after all checks.
# Use n.consume(n.prior(step_id),"r(x)","Substitute the computed value",direct=[]) for a carried result.
# Reuse one premise ID across steps with the respective purposes. The original claim is retained.
# Legacy n.argument(id,at,claim,inputs=[...],allowed=[...]) has no such mapping.
# Or replace allowed= by goals=[(at,claim,allowed), ...] for distinct outputs at ONE inference.
# Inputs are existing premise IDs, n.prior(step_id) for the exact earlier conclusion,
# or n.use(target,claim,kind="definition" or "earlier_result",at=None,producer=None,occurrence=None).
# at defaults to the consuming span. producer selects a necessary proof step of target.
# occurrence requires an exact internal proof reference. Handle other roles explicitly.
# Keep hypotheses, context, risks and citations explicit. Use the primitives below for exceptions.
n.clause(id,at,claim,check=None,allowed=None)
n.premise(id,kind,at,claim,deps=(),step=None,support=())
n.support(premise,producer,step,why) # bind a needed construction in a different registered proof
n.infer(id,at,claim,premises,allowed=[...]) # substantive local inference, precise conclusion and allowed inputs
n.step(id,at,claim,premises,local=None,allowed=()) # separate check below or ordinary connective
n.local(step_id,allowed=[...],claim=None) # select a previously entered inference for a separate Lean goal
n.check(id,kind,at,claim,step=None,allowed=())
n.risk(id,kind,at,claim,checks)
n.reference(occurrence,role,reason,target=None,use=None,step=None,premise=None,label_owner=None)
r.contribution(id,kind,at,claim,nodes,problems=())
r.locate(id, "statement", "paper.pdf", first_page) # only after inspecting an unresolved rendered passage
report=r.save() # preflight candidate.json. Inspect every listed section. When navigation is returned use
# import mpv_source; index=mpv_source.review_index(report) to group questions at the same location. Each item is
# [section, zero-based index, hints]. Read mpv_source.review_items(report,index,[0,2]) for full groups
# or source-preflight-report.json for original evidence. Do not infer a review verdict from the index.
Each at is a line number, (start,end), (start,end,unique_exact_quote) in the entrypoint, or a source pointer object.
IDs are literal. Use unique IDs across the paper, with a regional prefix when partitioned.
n.row and r.data are normal transport dictionaries for other required fields,
including every citation use and external result. Dependencies are lists of node IDs. proof_at is the full proof span.
For a unique printed proof with whole_proof_lines, use tex= and proof_at="named". Inspect proof_occurrences
on that label and register every use, including the heading, with its own role. On fresh whole papers the
builder also widens plain line fragments inside that named proof. Inspect r.proof_bindings and keep step
locators separate. Use explicit quote pointers for mixed lines.
printed is the actual printed number, prose is a supplemental definition number. Other unnumbered nodes use inline.
Use label_owner only for a reference to a registered definition or construction inside a printed statement.
Then label_owner names the printed parent, target names the actual part, and both the parent statement and
the consumer need their own explicit dependency on that part. Bind proof uses to the actual consuming premise.
Keep any use of the full result as a separate dependency. Explain the distinction in reason.
A typed assertion retains type_inputs separately from the local allowed list. Neither implies the other.
When a proof cites a whole earlier section or subsection for a specific internal fact, keep the
literal reference and use role="proof", target=<fact node ID>, without label_owner or local fields.
The controller checks the unique label on the numbered heading, inclusion in the earlier section
and an explicit proof edge and premise using that fact at the exact occurrence. Never assign the
section label to the fact itself. A roadmap alone stays background.
Set main=True on main results. Use infer as the lower-level option for each independently checkable substantive
inference. State the exact intermediate result under the available premises. Use step where the inference
has a different dedicated risk or construction check, or only needs a proof fragment. Keep a single record
for a reused inference, with distinct actual consumers. Use step(local=True,allowed=[...]) or a local check ID ONLY when that exact
assertion is a required proof_step goal. For a more precise check at the same inference use local with claim=
or an explicit check instead. Keep the full argument and required premises, risk checks,
and separately registered citations. Include a clause for every node. For each compound clause pass allowed=[...]
for its own exact statement_clause check, including allowed=[] when no other item is needed. Alternatively bind an
existing check by ID. Distinguish successive arrows, substitutions and separate directions. Do not grant all the
owner's permissions by default. Inspect high_impact in the preflight before dependent claims. A foundational
definition may need its own check even with one clause. Compare each allowed= list to the actual local proof,
including available hypotheses and earlier premise origins. A clause may be stated with definitions alone but
proved from another theorem. Identify the exact theorem the manuscript invokes for that clause. Keep that
proof edge separate from the type and do not copy the entire parent dependency list mechanically.
On revisions start with r.changes(report,owner) for the edited facts and their consumers, including
removed links. Use r.amendments(report,owner,role,name) for before/after fields. Inspect other_fields, every open objection and all affected goals. The paths are navigation only.
Start with r.pressure(report) for co-located goal shortages, reference disagreements and compound outputs.
Compare the actual statements, risks and proof steps before changing anything. Remote checks, shared
arguments and different owners may explain a signal. No authoring tool endorses a correspondence.
Then use r.role_questions(report) and r.object_questions(report,exclude_roles=True). On rework use changes_only=True for
new or affected navigation, and still address each open objection separately. Grouped prompts share a reason only.
Call r.trace_inputs(report,owner,step) for the exact local facts, prior results and permissions.
Use r.object_questions(report,owner,include_inspect=True,exclude_roles=True) for tentative alternatives. Keep the
original statement, risk checks, permissions and actual proof inputs distinct.
Print r.questions(report) after a successful preflight. Filter by owner using r.questions(report,id). Follow the numbered evidence in source-arguments.json
only for the relevant questions. Split genuinely independent goals, check restrictions and supplied data,
and distinguish a formula, its theorem and an actual construction. These prompts never authorize an edit.
Read first_pass.consumer_questions together by consuming step before submission. For no_local_goal
decide whether to call local(). For check_use_site distinguish the place of use from the origin.
For statement_or_construction check whether the theorem statement suffices. If the proof uses an
actual construction, supply its exact producer with support() or a supporting_sources entry, retaining
the original citation. Never add a dependency or a goal merely to remove a hint. Inspect unresolved
incomplete_pdf_ranges even when a start page is filled. This helper supplies no judgments."""


def _items(value):
    if isinstance(value, (str, bytes, dict)):
        raise ValueError("Supply a sequence of IDs or rows, not a string or dictionary.")
    return list(value)


def _detached(query):
    """Keep caller edits out of the shared index. Copy only selected rows."""
    @wraps(query)
    def run(*args, **kwargs):
        return deepcopy(query(*args, **kwargs))
    return run


class Registry:
    def __init__(self):
        self.root = Path(__file__).resolve().parent
        self.request = json.loads((self.root / "request.json").read_text(encoding="utf-8"))
        role = self.request["task"]["role"]
        if role == "inventory_partition":
            assignment = self.request["inventory_region"]
        elif role == "inventory" and self.request.get("single_registry"):
            assignment = self.request["single_registry"]
        else:
            raise ValueError("Use this builder only for the assigned source inventory.")
        files = json.loads((self.root / "source-index.json").read_text(encoding="utf-8"))["files"]
        self.file = next(row["file"] for row in files if row["source"] == assignment["file"])
        labels = assignment.get("labels", []) if role == "inventory" else self.request.get("regional_source_labels", [])
        self._named = {hint["label"]: hint for hint in labels
                       if hint.get("whole_proof_lines") and hint["file"] == assignment["file"]}
        self.proof_bindings = {}
        self.data = {key: [] for key in ("nodes", "citation_uses", "contributions", "excluded", "external_results",
                                         "materials", "premises", "references", "sections", "problems")}
        if role == "inventory":
            self.data["sections"] = assignment["sections"]
        if self.request["targets"]:
            self.data["scope_resolution"] = []

    def at(self, loc):
        if isinstance(loc, dict):
            return loc
        if type(loc) is int:
            loc = (loc, loc)
        if not isinstance(loc, (tuple, list)) or len(loc) not in (2, 3):
            raise ValueError("A passage needs explicit line numbers.")
        return {"file": self.file, "lines": list(loc[:2]), **({"quote": loc[2]} if len(loc) == 3 else {})}

    def _named_span(self, id, tex, at, proof_at, proof_section):
        """Choose a literal draft locator only. Never supply claims, edges or reference roles."""
        hint = self._named.get(tex)
        statement = self.at(at)
        if (not hint or set(statement) != {"file", "lines"} or statement["file"] != self.file
                or not statement["lines"][0] <= hint["line"] <= statement["lines"][1]):
            if proof_at == "named":
                raise ValueError(f"{id}: specify a full proof span. No unique whole-line proof for this statement.")
            return proof_at, proof_section
        span = hint["named_proof"]
        first, last = span["start_line"], span["end_line"]
        if proof_at != "named":
            if (proof_at is None or isinstance(proof_at, dict) or self.request["targets"]
                    or self.request.get("scope") != "whole-paper" or not self.request.get("fresh_manuscript")):
                return proof_at, proof_section
            fragment = self.at(proof_at)
            a, b = fragment["lines"]
            if ("quote" in fragment or not all(type(x) is int for x in (a, b))
                    or not first <= a <= b <= last):
                return proof_at, proof_section
        if proof_section is None:
            sections = self.data["sections"] or self.request.get("common_source_sections", [])
            starts = [(s["source"]["start_line"], s["id"]) for s in sections
                      if s["source"]["file"] == span["file"] and s["source"]["start_line"] <= first]
            if starts:
                proof_section = max(starts)[1]
        self.proof_bindings[id] = {"label": tex, "requested": proof_at, "lines": [first, last],
                                   "occurrences": hint.get("proof_occurrences", [])}
        return (first, last), proof_section

    def node(self, id, kind, label, at, section, *, main=False, printed=None, prose=None, tex=None,
             statement=(), proof=(), context=(), proof_at=None, proof_section=None, parent=None):
        if prose is not None and (kind != "definition" or printed is not None):
            raise ValueError("Only an unnumbered definition can use prose=.")
        if proof_at == "named" or (tex in self._named and kind in {"theorem","lemma","claim","corollary","proposition"}):
            proof_at, proof_section = self._named_span(id, tex, at, proof_at, proof_section)
        row = dict(id=id, kind=kind, label=label, main_result=main, source=self.at(at), section=section,
                   printed_number=printed, tex_label=tex, supplement_number=prose, scope_role="target",
                   ordinal=len(self.data["nodes"])+1, origin="numbered" if printed is not None else
                   "prose" if prose is not None else "inline", parent_item=parent, sources=[],
                   proof_source=self.at(proof_at) if proof_at is not None else None, proof_section=proof_section,
                   statement_dependencies=_items(statement), proof_dependencies=_items(proof),
                   context_dependencies=_items(context), clauses=[], proof_steps=[], required_checks=[], risks=[],
                   pdf_location=None, proof_pdf_location=None)
        if proof_at is not None and proof_section is None:
            row["proof_section"] = section
        self.data["nodes"].append(row)
        return Node(self, row)

    def locate(self, id, part, file, page):
        """An authored start pointer. The graph reviewer must still check the rendered evidence."""
        matches = [row for row in self.data["nodes"] if row["id"] == id]
        if (len(matches) != 1 or part not in {"statement", "proof"} or type(page) is not int or page < 1
                or not isinstance(file, str) or not file or part == "proof" and not matches[0]["proof_source"]):
            raise ValueError("Select an existing node, source part, frozen PDF file and physical start page.")
        key = "pdf_location" if part == "statement" else "proof_pdf_location"
        value = {"file":file, "page":page, "box":None}
        if matches[0][key] and matches[0][key] != value:
            raise ValueError("Conflicting page pointers for the same source part.")
        matches[0][key] = value

    def contribution(self, id, kind, at, claim, nodes, problems=()):
        self.data["contributions"].append(dict(id=id, kind=kind, source=self.at(at), claim=claim,
                                                nodes=_items(nodes), problems=_items(problems)))

    def _index(self, report, owner):
        if not report.get("ok") or not report.get("argument_index"):
            raise ValueError("Refresh the source preflight before reading questions.")
        meta = report["argument_index"]
        raw = (self.root/"source-arguments.json").read_bytes()
        fingerprint = hashlib.sha256(raw).hexdigest()
        if fingerprint != meta["sha256"]:
            raise ValueError("Refresh the source preflight before reading questions.")
        # Verify the actual file on every query, even for a warm cache.
        cached, index = getattr(self, "_argument_cache", (None, None))
        if cached != fingerprint:
            index = json.loads(raw)
            self._argument_cache = fingerprint, index
        if owner is not None and owner not in index["arguments"]:
            raise ValueError("Unknown owner.")
        if meta["inventory_sha256"] != index["inventory_sha256"]:
            raise ValueError("Different inventory.")
        return index

    @_detached
    def roles(self, report, owner, target=None):
        """Look up declared roles, proof uses and bare permissions without conflation."""
        book=self._index(report,owner)
        row=book["object_uses"]["owners"][owner]
        unknown=[c["id"] for c in book["arguments"][owner]["clauses"] if "roles" not in c]
        if "roles" not in row:
            raise ValueError("Refresh the preflight to inspect dependency roles.")
        matrix=row["roles"]
        return dict(unknown=unknown,inputs=matrix if target is None else {target:matrix.get(target,{})},
                    advisory_only=True)

    @_detached
    def role_questions(self, report, owner=None, *, changes_only=False, include_inspect=True):
        """Read a shared object and all its affected clauses together."""
        book=self._index(report,owner)
        index=book["object_uses"]
        delta=report["argument_index"].get("object_delta",{})
        if delta and delta["current"]!=book["inventory_sha256"]:
            raise ValueError("Different role question delta.")
        groups={}
        for nid,row in index["owners"].items():
            if owner is not None and owner!=nid:
                continue
            repeated=set(delta.get("unchanged_roles",{}).get(nid,()))
            if "role_keys" not in row:
                raise ValueError("Refresh the preflight to inspect dependency roles.")
            for j in sorted(map(int,row["role_keys"])):
                q=row["questions"][j]
                if (changes_only and j in repeated) or (not include_inspect and q["level"]=="inspect"):
                    continue
                item=groups.setdefault((nid,tuple(q["related"])),dict(node=nid,
                    roles={k:row["roles"].get(k,{}) for k in q["related"]},sites=[]))
                item["sites"].append(dict(index=j,question=index["prompts"][q["rule"]],**q))
        return list(groups.values())

    @_detached
    def object_questions(self, report, owner=None, *, include_inspect=False, changes_only=False, exclude_roles=False):
        """Group author prompts, keeping each local consumer and its evidence IDs."""
        index=self._index(report,owner)["object_uses"]
        delta=report["argument_index"].get("object_delta",{})
        if delta and delta["current"]!=report["argument_index"]["inventory_sha256"]:
            raise ValueError("Different object question delta.")
        groups={}
        for nid,row in index["owners"].items():
            if owner is not None and owner!=nid:
                continue
            repeated=set(delta.get("unchanged",{}).get(nid,[]))
            for j,q in enumerate(row["questions"]):
                if exclude_roles and str(j) in row.get("role_keys",{}):
                    continue
                if changes_only and j in repeated:
                    continue
                if not include_inspect and q["level"]=="inspect":
                    continue
                key=(nid,q["rule"],tuple(q["related"]),q["level"])
                obj=groups.setdefault(key,dict(node=nid,rule=q["rule"],level=q["level"],
                    question=index["prompts"][q["rule"]],related=q["related"],uses=[]))
                obj["uses"].append({f:q[f] for f in ("step","file","lines","parts")})
        return list(groups.values())

    @_detached
    def object_context(self, report, owner=None):
        """Show even weak or duplicate observations with the reason for folding each."""
        flow = self._index(report, owner)["object_uses"]
        return [dict(c, node=nid, question=flow["prompts"][c["rule"]])
                for nid, row in flow["owners"].items() if owner is None or nid == owner
                for c in row.get("context", [])]

    @_detached
    def uses_of(self, report, *, target=None, premise=None):
        """Look up a node ID or a shared premise ID without searching mathematical text."""
        if (target is None) == (premise is None):
            raise ValueError("Choose exactly one target or premise.")
        index = self._index(report, None)
        result = []
        for pid, fact in index["premises"].items():
            if premise is not None and pid != premise:
                continue
            for owner, sid, span in fact["consumers"]:
                site = index["object_uses"]["owners"][owner]["steps"][sid]
                use = next((u for u in site.get("input_uses", []) if u["premise"] == pid), None)
                if target is not None and target not in fact["dependencies"] and target not in (use or {}).get("through",()):
                    continue
                result.append(dict(node=owner, step=sid, at=span, premise=pid, kind=fact["kind"],
                                   source=fact["source"], producer=fact["step"], support=fact["support"],
                                   dependencies=fact["dependencies"], use=use))
        return result

    @_detached
    def trace_inputs(self, report, owner, step):
        """Follow actual prior-step links once. Never turn an indirect path into a premise."""
        index=self._index(report,owner)
        records=index["arguments"][owner]
        steps={s["id"]:s for s in records["steps"]}
        graph=index["object_uses"]["owners"][owner]["steps"]
        if step not in graph:
            raise ValueError("Unknown inference of this owner.")
        todo=[step]
        found,inputs,locations={},{},set()
        while todo:
            sid=todo.pop()
            if sid in found:
                continue
            row=steps[sid]
            site=graph[sid]
            locations.add(row["at"])
            goals={k:records["checks"][k] for k in site["goals"]}
            locations.update(c["at"] for c in goals.values())
            found[sid]={**row,**site,"goals":goals}
            for pid in row["inputs"]:
                p=index["premises"].get(pid)
                inputs[pid]=p
                if p is not None:
                    locations.add(p["source"])
                    locations.update(e["at"] for e in p["support"])
            todo.extend(origin for origin,_ in site["prior"])
        return dict(node=owner,step=step,regional=index["regional"],steps=found,premises=inputs,
                    spans={j:index["spans"][j-1] for j in sorted(locations) if j},
                    advisory_only=True)

    @_detached
    def questions(self, report, owner=None):
        """Select just the cues, without rereading the generated evidence index."""
        index=self._index(report,owner)
        return [{**q, "node":nid, "question":index["prompts"][q["rule"]]}
                for nid,row in index["arguments"].items() if owner is None or owner==nid
                for q in row["focus"]]

    def _amendments(self, report):
        ref=(report.get("argument_index") or {}).get("argument_changes")
        if not ref:
            return None
        current=self._index(report,None)["inventory_sha256"]
        raw=(self.root/"argument-amendments.json").read_bytes()
        if ref["inventory"]!=current or hashlib.sha256(raw).hexdigest()!=ref["sha256"]:
            raise ValueError("Rebuild the revision comparison against this inventory.")
        stamp,record=getattr(self,"_amendment_cache",(None,None))
        if stamp!=ref["sha256"]:
            record=json.loads(raw)
            self._amendment_cache=ref["sha256"],record
        if record["changes"]["inventory"]!=current or record["changes"]["prior"]!=ref["prior"]:
            raise ValueError("Different revision pair.")
        return record

    @_detached
    def amendments(self, report, owner, role=None, name=None):
        """Read only changed fields on a selected fact, including deleted material."""
        record=self._amendments(report)
        if not record:
            return None
        return [d for d in record["details"] if d["key"][0]==owner and
                (role is None or role==d["key"][1]) and (name is None or name==d["key"][2])]

    @_detached
    def changes(self, report, owner=None):
        """Exact local changes and paths through old and current consumer edges."""
        record=self._amendments(report)
        if not record:
            return None
        delta=record["changes"]
        if owner is None:
            return delta
        result={k:[row for row in delta[k] if row[0]==owner] for k in ("added","removed","edited")}
        cause={tuple(k):parent for k,parent in delta["follow"]}
        paths=[]
        for k in cause:
            if k[0]!=owner:
                continue
            path=[list(k)]
            while tuple(path[-1]) in cause:
                if len(path)>len(cause):
                    raise ValueError("Invalid change path.")
                path.append(cause[tuple(path[-1])])
            paths.append(path[::-1])
        return {**result,"paths":paths,"other_fields":delta["other_fields"],"advisory_only":True}

    def pressure(self, report, owner=None):
        """Conditional source navigation. No dependency, owner or decision is inferred."""
        preview = report.get("independent_census_preview") or {}
        sites = preview.get("author_sites",{}).get("sites",[])
        return [deepcopy(row) for row in sites if owner is None or row["node"]==owner]

    def save(self, *, preflight=True):
        name = "candidate.json"
        (self.root/name).write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        if preflight:
            if self.proof_bindings:
                print(json.dumps({"draft_named_proofs": self.proof_bindings}), flush=True)
            missing = [(n["id"], c["id"]) for n in self.data["nodes"] if len(n["clauses"]) > 1
                       and n["statement_dependencies"] for c in n["clauses"]
                       if c["check"] is None and "allowed_dependencies" not in c]
            if missing:
                raise ValueError("Select allowed=[...] (or [] for none) or link an exact check for each clause: "
                                 + str(missing))
            # Large inventories can produce a report longer than the tool's
            # output window. Preserve it and put actionable questions first.
            reply = subprocess.run([*self.request["source_preflight"]["command"], name],
                                   cwd=self.root, check=True, stdout=subprocess.PIPE)
            report = json.loads(reply.stdout)
            if len(reply.stdout) <= 16000:
                print(reply.stdout.decode("utf-8"))
            else:
                target = self.root/"source-preflight-report.json"
                target.write_bytes(reply.stdout)
                index = review_index(report)
                (self.root/"source-review-index.json").write_text(
                    json.dumps(index, ensure_ascii=False, separators=(",",":")),encoding="utf-8")
                brief=first_read(report)
                brief["navigation"]={"file":"source-review-index.json","groups":len(index["groups"]),
                                    "items":sum(len(g["items"]) for g in index["groups"])}
                print(json.dumps(brief, ensure_ascii=False, separators=(",",":")))
            return report


def review_index(report):
    """Group navigation by TeX location, keeping each independent question addressable."""
    rows, groups, parts = [], {}, {}
    def group(row):
        src = row.get("source") or {}
        if isinstance(src, dict) and "file" in src and "start_line" in src:
            return [src["file"],src["start_line"],src.get("end_line",src["start_line"])]
        if "file" in row:
            if isinstance(row.get("lines"),list):
                return [row["file"],*row["lines"]]
            if "start_line" in row:
                return [row["file"],row["start_line"],row.get("end_line",row["start_line"])]
        for k in ("at","passage"):
            if isinstance(row.get(k),list):
                return [k,*row[k]]
        return [row.get("node") or row.get("item") or "general"]
    def visit(value, path):
        if not value:
            return
        if isinstance(value,dict) and path in ((),("independent_census_preview",),
                ("independent_census_preview","passage_questions"),
                ("independent_census_preview","author_sites"),("first_pass",),("proof_context_preview",)):
            for name, item in value.items():
                visit(item,path+(name,))
            return
        field = ".".join(path)
        if not isinstance(value,list):
            parts[field] = value
            return
        for n,item in enumerate(value):
            rec = item if isinstance(item,dict) else {}
            key = json.dumps(group(rec),ensure_ascii=False)
            if key not in groups:
                groups[key] = len(rows)
                rows.append({"at":group(rec),"items":[]})
            # The path addresses the full unmodified item. Keep separate entries
            # even when the location, claim or mathematical owner is identical.
            ids = {k:rec[k] for k in ("node","step","item","observation","candidate","rule","kind",
                    "compare_kind","claim","risk","target","shortfall","check_use_site","compare")
                   if k in rec and not isinstance(rec[k],dict)}
            rows[groups[key]]["items"].append([field,n,ids])
    visit(report,())
    blob = json.dumps(report,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()
    return {"content_sha256":hashlib.sha256(blob).hexdigest(),"advisory_only":True,
            "sections":sorted(parts),"groups":rows}


def review_items(report, index, numbers):
    """Resolve a set of zero-based location groups against the exact preflight edition."""
    blob = json.dumps(report,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()
    if hashlib.sha256(blob).hexdigest()!=index["content_sha256"]:
        raise ValueError("Review index belongs to a different preflight. Regenerate it.")
    if review_index(report)["groups"] != index["groups"]:
        raise ValueError("Inconsistent preflight index. Regenerate it.")
    result = []
    for number in numbers:
        if type(number) is not int or not 0 <= number < len(index["groups"]):
            raise ValueError("Invalid review group.")
        for field, n, _ in index["groups"][number]["items"]:
            item = report
            for key in field.split("."):
                item = item[key]
            result.append([field,n,item[n]])
    return result


def first_read(report):
    """Compact navigation for the author. Always retain all diagnostics on disk."""
    notes = report.get("first_pass",{})
    return {"ok":report["ok"],"publication":False,"full":"source-preflight-report.json",
            "read":"Inspect every populated section below before submitting. Re-run after edits.",
            "sections":[k for k,v in report.items() if v is not None and v!=[] and k!="first_pass"],
            "first_pass_sections":[k for k,v in notes.items() if v],
            "urgent":{k:v for k,v in report.items() if k in
                      {"argument_index","missing_input_uses","missing_clause_roles","invalid_clause_roles","incomplete_pdf_ranges","pdf_reading_queue","unbound_local_citation_context",
                       "join_ok","waiting_for_regions","routing_advice","step_exceptions","step_action","step_template","error"}},
            "compare_sites":[[p["node"],p["rule"],p.get("step",p.get("risk",p.get("target",p.get("observation"))))]
                             for p in (report.get("independent_census_preview") or {}).get("author_sites",{}).get("sites",[])],
            "consumers":[[r["node"],r["step"],r["at"],{k:v for k,v in r.items() if k not in ("node","step","at")}]
                         for r in notes.get("consumer_questions",[])]}


class Node:
    def __init__(self, registry, row):
        self.r, self.row = registry, row

    def _ids(self, values):
        names = _items(values)
        if (any(not isinstance(v, str) or not v.strip() or v == self.row["id"] for v in names)
                or len(names) != len(set(names))):
            raise ValueError("Specify distinct non-self source nodes.")
        return names

    def _role_inputs(self, uses, defines, background, local, via, allowed):
        statement = self._ids(uses)
        body, context, checks = map(self._ids,(defines,background,local))
        direct = set(statement + body)
        if direct.intersection(context+checks) or set(context).intersection(checks):
            raise ValueError("Separate direct, background and local-only inputs at this clause.")
        if not set(checks) <= set(allowed):
            raise ValueError("A check-only use cannot grant new permission.")
        paths = []
        for pair in _items(via):
            if not isinstance(pair,(tuple,list)) or len(pair)!=2:
                raise ValueError("Give each indirect use as (target,provider).")
            target,provider = self._ids(pair)
            path = dict(target=target,provider=provider)
            if provider not in direct or target in direct.union(context,checks) or path in paths:
                raise ValueError("Choose one distinct local route through a declared input.")
            paths.append(path)
        return dict(type_inputs=statement, roles=dict(definition=body,background=context,check_only=checks,via=paths))

    def _update_roles(self, row, fields):
        # Remove only the withdrawn occurrence, never a sibling's edge or a proof input.
        def targets(c,field):
            r = c.get("roles",{})
            if field=="statement_dependencies":
                return c.get("type_inputs",[])+r.get("definition",[])
            return r.get("background",[])
        for field in ("statement_dependencies","context_dependencies"):
            edges = self.row[field]
            withdrawn = set(targets(row,field))-set(targets(fields,field))
            for other in self.row["clauses"]:
                if other is not row:
                    withdrawn.difference_update(targets(other,field))
            self.row[field] = list(dict.fromkeys([x for x in edges if x not in withdrawn]+targets(fields,field)))
        row.update(fields)

    def state(self, id, at, claim, *, uses, allowed, defines=(), background=(), local=(), via=()):
        """Declare one assertion and the inputs of its body, meaning and check."""
        permissions = self._ids(allowed)
        fields = self._role_inputs(uses,defines,background,local,via,permissions)
        if any(c["id"] == id for c in self.row["clauses"]):
            raise ValueError("Duplicate assertion.")
        self.clause(id, at, claim, allowed=permissions)
        self._update_roles(self.row["clauses"][-1],fields)

    def classify(self, id, *, uses, defines=(), background=(), local=(), via=()):
        rows = [c for c in self.row["clauses"] if c["id"]==id]
        if len(rows)!=1:
            raise ValueError("Select one existing clause.")
        row=rows[0]
        permissions=row.get("allowed_dependencies")
        if permissions is None:
            goals=[g for g in self.row["required_checks"] if g["id"]==row["check"] and g["kind"]=="statement_clause"]
            if len(goals)!=1:
                raise ValueError("Bind a distinct statement check with exact permissions first.")
            permissions=goals[0]["allowed_dependencies"]
        fields = self._role_inputs(uses,defines,background,local,via,permissions)
        self._update_roles(row,fields)

    @staticmethod
    def use(target, claim, *, kind, at=None, producer=None, occurrence=None, name=None):
        if kind not in ("definition", "earlier_result") or (producer is not None and kind != "earlier_result"):
            raise ValueError("A proof construction needs an explicit earlier result.")
        return ("use", target, claim, kind, at, producer, occurrence, name)

    @staticmethod
    def prior(step):
        return ("prior", step)

    @staticmethod
    def consume(item, subject, purpose=None, *, direct, goals=None, through=()):
        """Name a particular use, not all possible consequences of the premise."""
        if purpose is None and isinstance(item, tuple) and item[:1] == ("use",):
            purpose = item[2]
        if not all(isinstance(v, str) and v.strip() for v in (subject, purpose)):
            raise ValueError("Specify the object and its use at this step.")
        return (item, subject, purpose, _items(direct), None if goals is None else _items(goals), _items(through))

    def reason(self, id, at, claim, *, uses, allowed=None, goals=None):
        """Compile the source inference and its full object-to-goal mapping together."""
        entries = _items(uses)
        if any(not isinstance(v, tuple) or len(v) != 6 for v in entries):
            raise ValueError("Wrap every input with consume().")
        return self._argument(id, at, claim, [v[0] for v in entries], allowed, goals, entries)

    def derive(self, id, at, claim, *, uses, outputs):
        """Compile explicitly named uses and their local permissions atomically.

        Each output is (name, locator, claim, additional_permissions). A
        premise may justify several outputs, never an unspecified sibling.
        """
        parts, entries = _items(outputs), _items(uses)
        positions, compiled, bound = {}, [], []
        for number, part in enumerate(parts, 1):
            if not isinstance(part, (list, tuple)) or len(part)!=4:
                raise ValueError("Name the output, source, claim and extra local permissions.")
            name, where, text, extra = part
            if not isinstance(name,str) or not name.strip() or name in positions:
                raise ValueError("Give each output a distinct name.")
            positions[name] = number
            compiled.append((where, text, self._ids(extra)))
        used = set()
        for entry in entries:
            if not isinstance(entry, tuple) or len(entry)!=6:
                raise ValueError("Describe each use with consume().")
            item, subject, purpose, direct, goals, through = entry
            if (not goals or any(not isinstance(g,str) or g not in positions for g in goals)
                    or len(set(goals))!=len(goals)):
                raise ValueError("Select distinct named outputs for each premise.")
            for g in goals:
                permissions=compiled[positions[g]-1][2]
                permissions.extend(d for d in self._ids(direct) if d not in permissions)
                used.add(g)
            bound.append((item,subject,purpose,direct,[positions[g] for g in goals],through))
        if not parts or used!=positions.keys():
            raise ValueError("Name the premises of every output or use reason for independent goals.")
        ids=self.reason(id,at,claim,uses=bound,goals=compiled)
        return dict(zip(positions,ids,strict=True))

    def argument(self, id, at, claim, *, inputs, allowed=None, goals=None):
        return self._argument(id, at, claim, inputs, allowed, goals, None)

    def _argument(self, id, at, claim, inputs, allowed, goals, entries):
        """Compile one inference atomically. No inferred hypotheses or ambient permissions."""
        if (allowed is None) == (goals is None):
            raise ValueError("Specify the exact permitted inputs or explicit local goals.")
        steps = self.row["proof_steps"]
        if any(s["id"] == id for s in steps):
            raise ValueError("Duplicate inference.")
        owner = self.row["id"]
        records = self.r.data["premises"]
        index = {p["id"]:p for p in records}
        if len(index) != len(records):
            raise ValueError("Ambiguous premise identity.")
        site = self.r.at(at)
        links, new, refs = [], [], []
        for pos, item in enumerate(_items(inputs), 1):
            if isinstance(item, str):
                key = item
                if key not in index or index[key]["node"] != owner:
                    raise ValueError("Select a previously registered local premise.")
            elif isinstance(item, tuple) and item[:1] == ("prior",):
                _, previous = item
                matches = [s for s in steps if s["id"] == previous]
                if len(matches) != 1:
                    raise ValueError("Select one previous inference of this owner.")
                key = "result:" + owner + "/" + previous
                origin = matches[0]
                prior = dict(id=key, node=owner, kind="earlier_result", step=previous,
                             claim=origin["claim"], source=origin["source"], dependencies=[])
                if key in index and index[key] != prior:
                    raise ValueError("Earlier result ID collision.")
                if key not in index:
                    new.append(prior)
                    index[key] = prior
            elif isinstance(item, tuple) and item[:1] == ("use",):
                _, target, why, kind, where, producer, occurrence, name = item
                if kind not in ("definition","earlier_result") or (producer is not None and kind != "earlier_result"):
                    raise ValueError("Choose an explicit definition or earlier result.")
                self._ids([target])
                key = name if name is not None else f"input:{owner}/{id}/{pos}"
                if not isinstance(key,str) or not key.strip() or key in index or not isinstance(why, str) or not why.strip():
                    raise ValueError("Give every use a distinct ID and a mathematical reason.")
                row = dict(id=key, node=owner, kind=kind, source=site if where is None else self.r.at(where),
                           claim=why, step=None, dependencies=[target])
                if producer is not None:
                    origins = [n for n in self.r.data["nodes"] if n["id"] == target]
                    found = [s for n in origins for s in n["proof_steps"] if s["id"] == producer]
                    if len(origins) != 1 or len(found) != 1 or found[0]["source"] == row["source"]:
                        raise ValueError("Missing, ambiguous or repeated producing passage.")
                    row["supporting_sources"] = [dict(source=found[0]["source"],role="earlier_result",reason=why,
                                                       producer=dict(node=target,step=producer))]
                if occurrence is not None:
                    refs.append(dict(node=owner, occurrence=occurrence, role="proof", reason=why,
                                     resolved_node=target, use=None))
                new.append(row)
                index[key] = row
            else:
                raise ValueError("Select premises by ID, use() or prior().")
            if key in links:
                raise ValueError("Repeated premise at one inference.")
            links.append(key)
        parts = _items(goals) if goals is not None else [(at, claim, allowed)]
        checks = []
        for pos, (where, goal, deps) in enumerate(parts, 1):
            key = f"local:{owner}/{id}" + (f":{pos}" if goals is not None else "")
            if not isinstance(goal, str) or not goal.strip() or any(
                    c["id"] == key for n in self.r.data["nodes"] for c in n["required_checks"]):
                raise ValueError("Supply distinct local check IDs and nonempty conclusions.")
            checks.append(dict(id=key, kind="proof_step", source=self.r.at(where), claim=goal,
                               step=id, allowed_dependencies=self._ids(deps)))
        if not checks or len({(json.dumps(c["source"],sort_keys=True),c["claim"]) for c in checks}) != len(checks):
            raise ValueError("Choose distinct goals. Use step() for a connective.")
        step = dict(id=id, source=site, claim=claim, premises=links)
        if entries is not None:
            step["input_uses"] = self._bindings(entries, links, steps, checks, index)
        edges = self.row["proof_dependencies"]
        direct = list(dict.fromkeys(d for k in links if index[k]["kind"] in ("definition","earlier_result")
                                    for d in index[k]["dependencies"]))
        self._ids(direct)
        edges.extend(d for d in direct if d not in edges)
        records.extend(new)
        self.r.data["references"].extend(refs)
        steps.append(step)
        self.row["required_checks"].extend(checks)
        return [c["id"] for c in checks]

    def _bindings(self, entries, links, steps, checks, index):
        bindings = []
        for pid, (_, subject, purpose, cited, selection, through) in zip(links, entries, strict=True):
            if selection is None and len(checks) == 1:
                selection = [1]
            if (not selection or any(type(j) is not int or not 1 <= j <= len(checks) for j in selection)
                    or len(selection) != len(set(selection))):
                raise ValueError("Select this input's actual local goals by one-based position.")
            self._ids(cited)
            self._ids(through)
            p = index[pid]
            if set(through).intersection(p["dependencies"]):
                raise ValueError("Use distinct direct and indirect paths for the same premise.")
            if p["kind"] == "earlier_result" and p["step"] and not any(s["id"] == p["step"] for s in steps):
                raise ValueError("The cited result must come from an earlier local step.")
            if (not set(cited) <= set(p["dependencies"]) or any(
                    not set(cited) <= set(checks[j-1]["allowed_dependencies"]) for j in selection)):
                raise ValueError("Direct inputs must be bound to this premise and allowed at each selected goal.")
            bindings.append(dict(premise=pid, subject=subject, purpose=purpose, direct=cited, through=through,
                                 goals=[checks[j-1]["id"] for j in selection]))
        return bindings

    def describe(self, step, uses):
        """Bind an existing inference after declaring its specialized local checks."""
        steps = self.row["proof_steps"]
        matches = [i for i,s in enumerate(steps) if s["id"] == step]
        if len(matches) != 1:
            raise ValueError("Choose one registered inference.")
        pos = matches[0]
        entries = _items(uses)
        row = steps[pos]
        index = {p["id"]:p for p in self.r.data["premises"] if p["node"] == self.row["id"]}
        if (any(not isinstance(u,tuple) or len(u)!=6 or not isinstance(u[0],str) or u[0] not in index for u in entries)
                or [u[0] for u in entries] != row["premises"]):
            raise ValueError("Describe the existing premise IDs in order.")
        checks = [g for g in self.row["required_checks"] if g["step"] == step]
        row["input_uses"] = self._bindings(entries, row["premises"], steps[:pos], checks, index)

    def clause(self, id, at, claim, check=None, allowed=None):
        record = dict(id=id, source=self.r.at(at), claim=claim, check=check)
        if allowed is not None:
            if check is not None:
                raise ValueError("Link an existing check or provide allowed=, not both.")
            record["allowed_dependencies"] = _items(allowed)
        self.row["clauses"].append(record)

    def premise(self, id, kind, at, claim, deps=(), step=None, support=()):
        row = dict(id=id, kind=kind, node=self.row["id"], source=self.r.at(at), claim=claim, step=step,
                   dependencies=_items(deps))
        if support:
            row["supporting_sources"] = _items(support)
        self.r.data["premises"].append(row)

    def support(self, premise, producer, step, why):
        """Copy the selected producer's span without moving the consuming citation."""
        names = [n for n in self.r.data["nodes"] if n["id"] == producer]
        matches = [p for p in self.r.data["premises"] if p["id"] == premise]
        if (len(names) != 1 or len(matches) != 1 or producer == self.row["id"]
                or matches[0]["node"] != self.row["id"] or producer not in matches[0]["dependencies"]
                or matches[0]["kind"] != "earlier_result" or not isinstance(why,str) or not why.strip()):
            raise ValueError("Choose one registered external producer of this local premise and explain its use.")
        spans = [s["source"] for s in names[0]["proof_steps"] if s["id"] == step]
        p = matches[0]
        if len(spans) != 1 or spans[0] in [p["source"], *(r["source"] for r in p.get("supporting_sources",[]))]:
            raise ValueError("Choose a unique producing step with a distinct exact source.")
        p.setdefault("supporting_sources",[]).append(dict(source=dict(spans[0]),role="earlier_result",reason=why,
                                                               producer=dict(node=producer,step=step)))

    def step(self, id, at, claim, premises, local=None, allowed=()):
        self.row["proof_steps"].append(dict(id=id, source=self.r.at(at), claim=claim, premises=_items(premises)))
        if local is True:
            self.local(id, allowed=allowed)
        elif local is not None:
            self.check(local, "proof_step", at, claim, step=id, allowed=allowed)
        elif allowed:
            raise ValueError("Specify a local check ID before setting allowed dependencies.")

    def infer(self, id, at, claim, premises, *, allowed):
        self.step(id, at, claim, premises, local=True, allowed=allowed)

    def local(self, step_id, *, allowed, claim=None):
        """A positive author decision, never a default for unexamined rows."""
        steps = [s for s in self.row["proof_steps"] if s["id"] == step_id]
        key = "local:" + self.row["id"] + "/" + step_id
        checks = self.row["required_checks"]
        if (len(steps) != 1 or any(c["id"] == key or c["step"] == step_id for c in checks)
                or (claim is not None and (not isinstance(claim, str) or not claim.strip()))):
            raise ValueError("Select a unique unchecked inference. Use check for distinct additional goals.")
        step = steps[0]
        checks.append(dict(id=key, kind="proof_step", source=step["source"], claim=claim or step["claim"],
                           step=step_id, allowed_dependencies=_items(allowed)))

    def check(self, id, kind, at, claim, step=None, allowed=()):
        self.row["required_checks"].append(dict(id=id, kind=kind, source=self.r.at(at), claim=claim, step=step,
                                                allowed_dependencies=_items(allowed)))

    def risk(self, id, kind, at, claim, checks):
        self.row["risks"].append(dict(id=id, kind=kind, source=self.r.at(at), claim=claim, checks=_items(checks)))

    def reference(self, occurrence, role, reason, target=None, use=None, step=None, premise=None, label_owner=None):
        row = dict(occurrence=occurrence, role=role, reason=reason, node=self.row["id"], resolved_node=target, use=use)
        if label_owner is not None:
            row["label_owner"] = label_owner
        if step is not None:
            row["local_step"] = step
        if premise is not None:
            row["local_premise"] = premise
        self.r.data["references"].append(row)
