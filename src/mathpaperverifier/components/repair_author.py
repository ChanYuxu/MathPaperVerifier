"""Worker-local source corrections. This builder cannot certify a proposal."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess


USAGE = """Use the supplied mpv_patch.py from a local Python script. It preserves untouched fields.
from mpv_patch import Patch
p = Patch()  # findings numbered 1..N in source-repairs.json pending order
p.show()  # compact index, original source ranges, diagnostics and available actions
f = p.find(1)  # finding record. p.node(1) reads its full base node, including all checks
p.change(1,'required_checks','existing-check-id',allowed_dependencies=['exact-node-id'])
# For mapped clauses give all the intended roles at this site. Sibling inputs are retained.
p.classify(1,'clause-id',uses=['node-id'],defines=[],background=[],local=[],via=[])
p.relate(1,'proof_dependencies',add=['node-id']) # or statement_dependencies, context_dependencies
p.relate(1,'allowed_dependencies',key='existing-check-id',remove=['node-id'])
p.relate(1,'premises',key='consuming-step-id',add=['existing-premise-id'])
# On mapped steps bind each added premise to its actual use. Retain other uses.
p.bind(1,'consuming-step-id','existing-premise-id','object','actual use',goals=['check-id'],direct=[],through=[])
p.premise(1,'new-id','Exact earlier fact',kind='definition',source=exact_span,dependencies=['node-id'],origin=None,at='consuming-step-id')
p.set(1,'proof_dependencies',['exact-node-id'])  # single node field
p.set(1,'clauses',new_clause,key=new_clause['id'])  # entire new or replacement row
p.reference(1,"ref:exact-id","proof","Explain this new occurrence",target="registered-id") # only for an expanded span
p.citation_role(1,"use-id","background","Explain attribution from the actual argument",direction="What is credited")
p.extend_risk(1,"risk-id",["additional-check-id"]) # source-located finding on the same owner and risk
p.local_from_step(1,"new-check-id",allowed=[...]) # only if the listed step IS the exact missing target
p.local(1,"new-check-id","Precise local proposition",allowed=[...]) # at the actual named inference
p.origin(1,'premise-id',None)  # only to correct a proposed premise introduction
p.decide(1,'Your source-grounded resolution')  # one per finding. apply=True selects its entire proposed bundle
p.save(scope_note=None)  # writes patch.json and runs the exact controller preflight
Use only relevant edits. Correct a failed proposal in your script and rerun. No inferred edits or decisions.
For existing references use their original 1-based string index. For a newly encompassed non-citation,
Patch.reference takes an occurrence ID and optional step, premise and label_owner. Keep dependencies explicit.
For a newly enclosed attribution from shared_attributions, inspect the passage and use
p.background(i, occurrence, original_use, reason, direction=...) for a new whole-item application.
New sources, operative evidence, or ambiguous readings require wider review.
For citation_role choose a finding on the exact use or step. Keep the current ID, source, and external result.
When a finding on the exact background use shows it concerns the whole item, leave role="background",
choose step=None and give reason and direction only. Preserve the previous step's local check.
To change attribution to a proof input, supply step, premises (include the consumed external input), context,
transition, direction and the result text. Only a single-use entry can receive a precise locator and new
correction. Preserve the original citation and include any source concern for independent checking.
The reference role is synchronized automatically. Preserve the dedicated local inference check and remove any
obsolete external input from the affected steps explicitly. Only then use retire=[...] for the unused external
premise at that exact citation. The prior record remains archived. Leave any doubtful citation operative for review.
See existing_checks and related_findings in p.show(). For repeated objections to the very same
inference, inspect each actual claim and its allowed inputs. If a single precise correction addresses
all of them, make that edit once and justify each resolution separately. Preserve distinct claims,
premises and risks. Inspect the full source and all linked concerns."""


def _digest(value):
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return sha256(data.encode()).hexdigest()


def index_rows(job):
    available = set(job["resolutions"]["available_bundles"])
    related = {}
    for index, entry in enumerate(job["pending"], 1):
        f = entry["finding"]
        if f.get("step"):
            related.setdefault((f["node"],f["step"]), []).append(index)
    rows = []
    for i, item in enumerate(job["pending"], 1):
        f = item["finding"]
        at = f.get("source") or {}
        step = f.get("step")
        scope = job.get("local",{}).get(f["node"],{})
        checks = [r["id"] for r in scope.get("checks", []) if step and r.get("step") == step]
        siblings = [n for n in related.get((f["node"],step), []) if n != i]
        rows.append({"index": i, "node": f["node"], "step": step,
                     **({"existing_checks": checks} if checks else {}),
                     **({"related_findings": siblings} if siblings else {}),
                     "source": [at.get(k) for k in ("file", "start_line", "end_line")],
                     "claim": f.get("claim"), "diagnostic": item.get("application_diagnostic"),
                     "bundle": f["id"] in available})
    return rows


class Patch:
    def __init__(self):
        self.root = Path(__file__).resolve().parent
        def read(name):
            return json.loads((self.root / name).read_text(encoding="utf-8"))
        self.request = read("request.json")
        self.job = read("source-repairs.json")
        self.data = read("patch-template.json")
        basis = self.request["inventory_rework_basis"]
        candidate = read(basis["path"])[basis["record_key"]]
        if not (_digest(candidate) == self.job["base_sha256"] == basis["sha256"]
                and self.data["assignment_sha256"] == self.job["assignment_sha256"]
                == _digest({k:v for k,v in self.job.items() if k != "assignment_sha256"})):
            raise ValueError("Stale source assignment or candidate.")
        self._nodes = {n["id"]: n for n in candidate["nodes"] if n["id"] in self.job["owners"]}
        self._premises = {p["id"]: p for p in candidate["premises"] if p["node"] in self._nodes}
        self._changes = {}

    def show(self):
        print(json.dumps(index_rows(self.job), ensure_ascii=False, indent=2))

    def find(self, i):
        if type(i) is not int or not 1 <= i <= len(self.job["pending"]):
            raise ValueError("Use a 1-based finding index.")
        return deepcopy(self.job["pending"][i-1]["finding"])

    def node(self, i):
        return deepcopy(self._nodes[self.find(i)["node"]])

    def decide(self, i, reason, *, apply=False):
        key = self.find(i)["id"]
        row = self.data["decisions"][i-1]
        if row["finding"] != key or row["reason"] or not isinstance(reason, str) or not reason.strip():
            raise ValueError("Give exactly one nonempty reason for each finding.")
        if type(apply) is not bool:
            raise ValueError("Use apply=True only to adopt an entire reviewed proposal.")
        if apply:
            if key not in self.job["resolutions"]["available_bundles"]:
                raise ValueError("No selectable bundle for this finding.")
            selected = self.data["apply_findings"]
            for group in self.job["resolutions"]["alternatives"]:
                if key in group["findings"] and set(selected).intersection(group["findings"]):
                    raise ValueError("Choose at most one of these alternatives.")
            selected.append(key)
        row["reason"] = reason

    def origin(self, i, premise, step):
        f = self.find(i)
        proposed = [e for e in f.get("registry_edits") or [] if e["operation"] == "register_premise"
                    and e["premise"]["id"] == premise]
        if len(proposed) != 1 or any(c["premise"] == premise for c in self.data["introductions"]):
            raise ValueError("Correct one specific proposed premise once.")
        self.data["introductions"].append({"finding": f["id"], "premise": premise, "step": step})

    def carve(self, i, key, reasons):
        finding = self.find(i)
        option = self.job.get("exclusions", {}).get(finding["id"], {}).get(key)
        if (not option or not isinstance(reasons, list) or len(reasons) != len(option["parts"])
                or not all(isinstance(r, str) and r.strip() for r in reasons)):
            raise ValueError("Select the assigned exclusion and explain all remaining passages.")
        if any(r["field"] == "exclude_around_statement" and r["key"] == key for r in self.data["updates"]):
            raise ValueError("Only one edit per exclusion.")
        self.data["updates"].append({"node": finding["node"], "field": "exclude_around_statement",
                                     "key": key, "value": {"finding": finding["id"], "reasons": list(reasons)}})

    def set(self, i, field, value, *, key=None):
        owner = self.find(i)["node"]
        node = self._nodes[owner]
        if field in {"add_reference", "citation_role", "extend_risk"}:
            if not isinstance(key,str) or not key.strip() or not isinstance(value,dict):
                raise ValueError("Specify the exact occurrence, risk or use and a complete resolution.")
        elif field == "references":
            if self.job["references"].get(key, {}).get("node") != owner or value.get("node") != owner:
                raise ValueError("Wrong reference owner or original string index.")
        elif field in {"premises", "clauses", "required_checks", "proof_steps"}:
            if not key or value.get("id") != key or field == "premises" and value.get("node") != owner:
                raise ValueError("Preserve the record identifier and owner.")
        elif key is not None or field not in node or field not in {
                "statement_dependencies", "proof_dependencies", "context_dependencies", "source", "sources", "proof_source",
                "pdf_location", "proof_pdf_location"}:
            raise ValueError("Expected an editable node field or an exact nested record.")
        token = (owner, field, key)
        if token in self._changes:
            raise ValueError("One update per record. Use change() to combine changes.")
        row = {"node": owner, "field": field, "key": key, "value": deepcopy(value)}
        self._changes[token] = row
        self.data["updates"].append(row)

    def extend_risk(self, i, risk, checks):
        f = self.find(i)
        if (not isinstance(checks, list) or not checks or not all(isinstance(c,str) and c.strip() for c in checks)
                or len(set(checks)) != len(checks)):
            raise ValueError("Select additional distinct checks.")
        self.set(i, "extend_risk", {"finding":f["id"], "add":checks}, key=risk)

    def relate(self, i, field, *, key=None, add=(), remove=()):
        """Compose explicit list changes without overwriting unrelated prior edits."""
        node = self.node(i)
        nested = {"premises":"proof_steps", "allowed_dependencies":"required_checks"}.get(field)
        if (nested and not key) or (not nested and (key is not None or field not in {
                "statement_dependencies","proof_dependencies","context_dependencies"})):
            raise ValueError("Identify one dependency list, check or consuming step.")
        if (not all(isinstance(xs,(tuple,list)) for xs in (add,remove))
                or not all(isinstance(x,str) and x.strip() for x in (*add,*remove))
                or len(set((*add,*remove))) != len(add)+len(remove) or not (add or remove)):
            raise ValueError("Select distinct explicit IDs to add or remove.")
        slot = nested or field
        existing = self._changes.get((node["id"],slot,key))
        if nested:
            record = existing["value"] if existing else {r["id"]: r for r in node[nested]}[key]
            current = record[field]
        else:
            current = existing["value"] if existing else node[field]
        if (set(add).intersection(current) or not set(remove) <= set(current)
                or field != "premises" and node["id"] in add):
            raise ValueError("Check the current list. Duplicate, self or missing link.")
        value = [x for x in current if x not in remove] + list(add)
        if nested:
            changes = {field:value}
            if field == "premises" and "input_uses" in record:
                changes["input_uses"] = [u for u in record["input_uses"] if u["premise"] not in remove]
            self.change(i, nested, key, **changes)
        elif existing:
            existing["value"] = value
        else:
            self.set(i, field, value)

    def classify(self, i, clause, **roles):
        """Compose one role edit with earlier changes and preserve all sibling uses."""
        if __package__:
            from .source_author import Node
        else:
            from mpv_source import Node
        draft=self.node(i)
        owner=draft["id"]
        for field in ("clauses","required_checks"):
            for key,row in enumerate(draft[field]):
                if change:=self._changes.get((owner,field,row["id"])):
                    draft[field][key]=deepcopy(change["value"])
            ids={v["id"] for v in draft[field]}
            draft[field].extend(deepcopy(change["value"]) for (oid,name,k),change in self._changes.items()
                                if oid==owner and name==field and k not in ids)
        original={}
        for field in ("statement_dependencies","context_dependencies"):
            if change:=self._changes.get((owner,field,None)):
                draft[field]=deepcopy(change["value"])
            original[field]=list(draft[field])
        Node(None,draft).classify(clause,**roles)
        row=next(c for c in draft["clauses"] if c["id"]==clause)
        # Earlier archives can lack both optional keys. Retain every existing field.
        pending = self._changes.get((owner,"clauses",clause))
        if pending:
            pending["value"] = deepcopy(row)
        else:
            self.set(i,"clauses",row,key=clause)
        for field,prior in original.items():
            if draft[field]!=prior:
                self.relate(i,field,add=[k for k in draft[field] if k not in prior],
                            remove=[k for k in prior if k not in draft[field]])

    def bind(self, i, step, premise, subject, purpose, *, goals, direct, through=()):
        """Update just the named use, including when a premise was added by this patch."""
        node = self.node(i)
        pending = self._changes.get((node["id"], "proof_steps", step))
        row = pending["value"] if pending else next((s for s in node["proof_steps"] if s["id"] == step), None)
        if not row or premise not in row["premises"]:
            raise ValueError("Bind an actual premise of this step after attaching it.")
        if not goals or not all(isinstance(v, str) and v.strip() for v in (subject,purpose)):
            raise ValueError("Specify subject, use and target check IDs.")
        for ids in (goals,direct,through):
            if (not isinstance(ids,(tuple,list)) or not all(isinstance(v,str) and v.strip() for v in ids)
                    or len(ids) != len(set(ids))):
                raise ValueError("Specify distinct IDs.")
        bindings = {u["premise"]:u for u in row.get("input_uses", [])}
        bindings[premise] = dict(premise=premise,subject=subject,purpose=purpose,goals=list(goals),
                                 direct=list(direct),through=list(through))
        self.change(i,"proof_steps",step,input_uses=[bindings[p] for p in row["premises"] if p in bindings])

    def premise(self, i, key, claim, *, kind, source, dependencies, origin, at):
        node = self.node(i)
        order = [s["id"] for s in node["proof_steps"]]
        if (key in self._premises or (node["id"],"premises",key) in self._changes
                or not isinstance(key,str) or not key.strip() or not isinstance(claim,str) or not claim.strip()
                or not isinstance(source,dict) or not isinstance(dependencies,(tuple,list))
                or at not in order or origin is not None and (origin not in order or order.index(origin) >= order.index(at))):
            raise ValueError("Supply a fresh premise with an exact earlier origin and consuming step.")
        self.relate(i, "premises", key=at, add=[key])
        self.set(i, "premises", {"node": node["id"], "id":key,"claim":claim,"kind":kind,"source":source,
                                 "dependencies":list(dependencies),"step":origin},key=key)

    def local(self, i, key, claim, *, allowed, kind="proof_step"):
        step = self.find(i).get("step")
        rows = self.node(i)
        target = [r for r in rows["proof_steps"] if r["id"] == step]
        if (len(target) != 1 or any(r["id"] == key for r in rows["required_checks"])
                or not isinstance(claim, str) or not claim.strip()
                or not isinstance(allowed, (list,tuple)) or rows["id"] in allowed):
            raise ValueError("Give one new check for the assigned step with exact allowed inputs.")
        self.set(i, "required_checks", {"id":key,"source":target[0]["source"],"step":step,"kind":kind,
                                       "claim":claim,"allowed_dependencies":list(allowed)},key=key)

    def local_from_step(self, i, key, *, allowed):
        """Opt in to an exact source target. Lean names confer no proof or dependency."""
        job = self.job.get("lean_registry", {})
        node = self.node(i)
        sid = self.find(i).get("step")
        step = next((r for r in node["proof_steps"] if r["id"] == sid), None)
        matches = [r for r in job.get("unchecked_steps", [])
                   if r["node"] == node["id"] and r["step"] == sid]
        if (not step or job.get("inventory_sha256") != self.job["base_sha256"]
                or len(matches) != 1 or not matches[0]["step_links"]
                or any(step[k] != matches[0][k] for k in ("source","claim","premises"))
                or any(r.get("step") == sid for r in node["required_checks"])
                or any(a == node["id"] and (b == "proof_steps" and c == sid
                       or b == "required_checks" and value["value"].get("step") == sid)
                       for (a,b,c),value in self._changes.items())):
            raise ValueError("Select one unchanged, unregistered source step with a draft binding.")
        self.local(i, key, step["claim"], allowed=allowed)

    def reference(self, i, occurrence, role, reason, *, target=None, step=None, premise=None, label_owner=None):
        row = dict(role=role, reason=reason, resolved_node=target)
        row.update({k:v for k,v in (("local_step",step),("local_premise",premise),
                                     ("label_owner",label_owner)) if v is not None})
        self.set(i,"add_reference",row,key=occurrence)

    def background(self, i, occurrence, original_use, reason, *, direction):
        finding = self.find(i)["id"]
        if not any(r["finding"] == finding and r["occurrence"] == occurrence
                   and r["original_use"] == original_use for r in self.job.get("shared_attributions", [])):
            raise ValueError("Select an exact shared attribution offered for this finding.")
        self.set(i,"add_reference",dict(finding=finding,original_use=original_use,
                                         reason=reason,direction=direction),key=occurrence)

    def citation_role(self, i, use, role, reason, *, direction, step=None, premises=(), context=(), transition="direct",
                      result=None, locator=None, correction=None, retire=()):
        row = dict(finding=self.find(i)["id"], role=role, reason=reason, direction=direction,
                   step=step, premises=list(premises), context=list(context), transition=transition)
        row.update({k:v for k,v in (("result",result),("locator",locator),("correction",correction)) if v is not None})
        if retire:
            row["retire"] = list(retire)
        self.set(i,"citation_role",row,key=use)

    def change(self, i, field, key, **changes):
        owner = self.find(i)["node"]
        existing = self._changes.get((owner, field, key))
        if existing:
            row = existing["value"]
        elif field == "references":
            row = self.job["references"][key]
        elif field == "premises":
            row = self._premises[key]
        elif field in {"proof_steps", "clauses", "required_checks"}:
            row = {r["id"]: r for r in self._nodes[owner][field]}[key]
        else:
            raise ValueError("Use change() for nested records.")
        if not changes or set(changes).intersection({"node", "id"}) or not changes.keys() <= row.keys():
            raise ValueError("Use the exact existing field names. Use set() for a replacement.")
        updated = {**row, **deepcopy(changes)}
        if existing:
            existing["value"] = updated
        else:
            self.set(i, field, updated, key=key)

    def save(self, *, scope_note=None):
        if any(not r["reason"].strip() for r in self.data["decisions"]):
            raise ValueError("Give a resolution for every finding.")
        if self.job["scope_checks"]:
            if not isinstance(scope_note,str) or not scope_note.strip():
                raise ValueError("Address the scope objections in scope_note.")
        elif scope_note is not None:
            raise ValueError("No scope objections are assigned here.")
        self.data["scope_note"] = scope_note
        path = self.root / "patch.json"
        if path.is_symlink():
            raise ValueError("Patch must be a local file.")
        path.write_text(json.dumps(self.data, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        subprocess.run([*self.request["patch_preflight"], path.name], cwd=self.root, check=True)
        return path.name
