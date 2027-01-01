"""Read-only comparison of two independently checked editions. Never grants inheritance."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
import json
import re

from ..core.bindings import compare_runs
from ..core.contracts import digest, load_json, require, receipt_pointer
from ..core.files import inside, tree_manifest, verify_tree
from ..core.repair_positions import checked_catalogue
from ..core.store import Store


LEVELS = ("citation_checks", "proof_checks", "interface_checks")


@dataclass
class Edition:
    run: Path
    request: dict
    edition: str
    step: str
    audit: dict
    inventory: dict
    rows: dict
    project: Path
    receipts: dict

    def reference(self):
        return dict(edition_id=self.edition, checkpoint=self.step, receipts=self.receipts,
                    checked_project_sha256=digest(self.audit["source_manifest"]))


def _ref(submission):
    return receipt_pointer(submission)


def edition(run, step=None):
    """Read one complete current check and the exact inventory bound to it."""
    run=run.resolve(strict=True)
    require((run/"state.sqlite3").is_file() and step in (*LEVELS,None), "Supply a native run and a known check.")
    request, binding=load_json(run/"request.json"), load_json(run/"bindings.json")
    require(binding["request_sha256"]==digest(request),"The saved request has changed.")
    verify_tree(run/"inputs/manuscript", binding["source"])
    records=Store(run).completed(only={"inventory",*LEVELS})
    key=step or next((k for k in LEVELS if k in records),None)
    require(key in records and "inventory" in records, "No current complete check with a bound inventory.")
    checked, registry=records[key],records["inventory"]
    for rec in (checked,registry):
        path=Path(rec["artifact"]).resolve(strict=True)
        require(path==(run/"artifacts"/rec["attempt"]).resolve(strict=True)
                and path.is_relative_to(run), "The receipt does not own this artifact.")
        verify_tree(path,rec["manifest"])
        require(load_json(path/"component-result.json")==rec["result"]
                and rec["result"]["outcome"]=="complete","The submitted result changed.")
        meta=load_json(path/"controller-context.json")
        require(meta["context"]["request_sha256"]==binding["request_sha256"],
                "The submitted evidence belongs to another request.")
        if rec is checked:
            require(meta["task"]["id"]==key and meta["inputs"]["inventory"]==_ref(registry),
                    "The retained inventory is not the one used by this check.")
    audit=checked["result"]["data"]
    rows=checked_catalogue(checked)
    root=inside(Path(checked["artifact"]),audit["project"])
    require(tree_manifest(root)==audit["source_manifest"] and rows and
            len(rows)==audit["audit_summary"]["local_declarations"],
            "Project or declaration inventory no longer matches the check.")
    return Edition(run,request,binding["source"]["sha256"],key,audit,registry["result"]["data"],rows,root,
                   {"inventory":_ref(registry),key:_ref(checked)})


def binder_display(row):
    """Diagnostic equality only. Preserve original term hashes for all review decisions."""
    normalized = dict(row)
    for key in ("type_expr_repr","expanded_type_expr_repr","body_expr_repr"):
        raw = row.get(key)
        if not isinstance(raw,str) or not raw.startswith("{") or "_hygCtx" not in raw:
            continue
        try:
            value = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(value,dict) or value.get("format")!="lean-expr-dag/1":
            continue
        for part in value.get("nodes",[]):
            if (isinstance(part,list) and len(part)>1 and part[0] in ("lam","forallE","letE")
                    and isinstance(part[1],str)
                    and all(k in part[1] for k in ('«_@».','"_hygCtx"','"_hyg"'))):
                part[1]=None
        normalized[key]=value
    return declaration_identity(normalized)


def declaration_identity(row):
    """A conservative byte/term comparison. It does not assert equivalence of renamed terms."""
    statement=("kind","type_expr_repr","expanded_type_expr_repr","type_dependencies","level_parameters",
               "is_proof","returns_prop","partial","unsafe")
    proof=("body_expr_repr","body_expr_archive","body_dependencies","body_type_dependencies","axioms")
    return (digest({k:row.get(k) for k in statement}),digest({k:row.get(k) for k in proof}))


def compare_declarations(before, after):
    def position(row):
        if row is None:
            return None
        return {"file":row.get("source_file"),"range":row.get("source_range"),"module":row["module"]}
    old={k:declaration_identity(v) for k,v in before.items()}
    new={k:declaration_identity(v) for k,v in after.items()}
    lost,added=old.keys()-new.keys(),new.keys()-old.keys()
    objects=defaultdict(list)
    for name in sorted(added):
        objects[new[name]].append(name)
    rows=[]
    for name in sorted(old.keys()|new.keys()):
        a,b=before.get(name),after.get(name)
        changes=[]
        if name in added:
            changes.append("added")
        elif name in lost:
            changes.append("removed")
        else:
            binder_only=old[name]!=new[name] and binder_display(a)==binder_display(b)
            if old[name][0]!=new[name][0]:
                changes.append("type_binder_names" if binder_only else "type")
            elif not a.get("type_expr_repr") or not b.get("type_expr_repr"):
                changes.append("type_evidence_missing")
            elif a.get("type")!=b.get("type") or a.get("expanded_type_fingerprint")!=b.get("expanded_type_fingerprint"):
                changes.append("rendering_only" if old[name]==new[name] and position(a)==position(b)
                               and a.get("source_sha256")==b.get("source_sha256") else "rendering")
            if old[name][1]!=new[name][1]:
                field="proof" if b.get("is_proof") else "definition"
                changes.append(field+"_binder_names" if binder_only else field)
            if position(a)!=position(b):
                changes.append("position")
            if a.get("source_sha256")!=b.get("source_sha256"):
                changes.append("source")
        item={"name":name,"changes":changes or ["exact"],"before":position(a),"after":position(b)}
        if changes:
            item["term_hashes"]={"before":old.get(name),"after":new.get(name)}
        if name in lost and objects.get(old[name]) and a.get("type_expr_repr"):
            item["possible_renames"]=objects[old[name]]
        rows.append(item)
    return {"counts":dict(Counter(c for r in rows for c in r["changes"])), "rows":rows}


def item_index(snapshot):
    mappings={m["node"]:m for m in snapshot.audit["mappings"]}
    result={}
    for node in snapshot.inventory["nodes"]:
        key=node["id"]
        require(key not in result, "Duplicate mathematical object in the frozen registry.")
        source=node.get("source") or {}
        labels=re.findall(r"\\label\s*\{([^{}]+)\}",source.get("excerpt",""))
        target=mappings.get(key,{})
        statement=target.get("statement")
        terms=snapshot.rows.get(statement,{})
        revision=digest({"node":node,"mapping":target,"lean":snapshot.audit["node_bindings"].get(key)})
        result[key]={"item_id":key,"revision_id":revision,"printed_label":node.get("printed_number"),
                     "tex_label":labels[0] if len(labels)==1 else None,"lean_declaration":statement,
                     "kind":node["kind"], "type":declaration_identity(terms)[0] if terms else None}
    return result


def compare_items(left, right, compatible):
    previous,current=item_index(left),item_index(right)
    index=defaultdict(set)
    for key,old in previous.items():
        for name in ("tex_label","lean_declaration","type"):
            if old[name]:
                index[(name,old[name])].add(key)
    rows=[]
    for key,item in current.items():
        leads=set()
        for name in ("tex_label","lean_declaration","type"):
            if item[name]:
                leads.update(index[(name,item[name])])
        if key in previous:
            leads.add(key)
        original=previous.get(key)
        before=left.audit["node_bindings"].get(key)
        after=right.audit["node_bindings"].get(key)
        actions=[]
        if not before or not after:
            actions.append("missing_evidence")
        if not compatible:
            actions.extend(["inheritance_forbidden","use_current_check"])
        if original is None or item["revision_id"]!=original["revision_id"]:
            actions.append("review_correspondence")
        if before and after:
            for field in ("environment","statement","statement_code","proof","proof_code","local_goals"):
                if before.get(field)!=after.get(field):
                    actions.append("recheck_"+field)
        if not actions:
            actions.append("same_record_candidate")
        rows.append({"current":item,"before":original,"possible_correspondences":sorted(leads),
                     "actions":actions})
    return {"rows":rows,"unmatched_originals":sorted(previous.keys()-current.keys()),
            "counts":dict(Counter(k for row in rows for k in row["actions"]))}


def migration(first, second, before=None, after=None):
    binding=compare_runs(first,second)
    old,new=edition(first,before),edition(second,after)
    compatible=(binding["policy_reuse_gate"] and not binding["scope_changes"]
                and not binding["component_changes"] and not binding["controller_changes"] and old.step==new.step)
    return {"schema":"mpv-migration/1","acceptance_inherited":False,"advisory_only":True,
            "before":old.reference(),"after":new.reference(),"bindings":binding,
            "mathematics":compare_items(old,new,compatible),
            "declarations":compare_declarations(old.rows,new.rows)}

