"""Optional stdlib-only helper for the author, copied to the assigned workspace."""
from hashlib import sha256
from pathlib import Path
import json

GUIDE = (
    "For an unchanged checked proof you may use from mpv_route import proposal. "
    "Read proof-route-focus.json and write proposal(rows), with one dict per decision: "
    "id,node,kind,step,steps,reason,added,allowed,affected_nodes. added and allowed are "
    "explicit disjoint lists of declaration names or 1-based indexes into that node's local list. "
    "Use a nested pair like [1,[4,8]] to select 1 and the inclusive range 4 through 8. "
    "For a routine node-level completion with no registered steps only, give step=None and steps=[]. "
    "Inspect every use before choosing. Run the compiler-backed candidate preflight on "
    "route-candidate.json. Use the full candidate for other changes or to dispute the suggested repair.")


def expand(plan, raw, rows):
    if sha256(raw).hexdigest()!=plan["base_sha256"] or not isinstance(rows,list) or not rows:
        raise ValueError("Use the current template and a nonempty list of explicit decisions.")
    value = json.loads(raw)
    registered = {row["id"] for row in value["repairs"]}
    for row in rows:
        if not isinstance(row,dict) or set(row)!={"id","node","kind","step","steps","reason","added","allowed","affected_nodes"}:
            raise ValueError(GUIDE)
        if not all(isinstance(row[key],str) and row[key].strip()
                   for key in ("id","node","reason","kind")) or row["node"] not in plan["targets"]:
            raise ValueError("Supply the actual target, step, ID, kind and justification.")
        definition = plan["targets"][row["node"]]
        if row["id"] in registered or row["kind"] not in {
                "routine_completion","local_repair","substantive_completion","alternative_proof"}:
            raise ValueError("Choose a unique ID, the actual kind and a specific justification.")
        node_level = (row["kind"]=="routine_completion" and definition["step_ids"]==[]
                      and row["step"] is None and row["steps"]==[])
        if (any(not isinstance(row[key],list) or (not row[key] and not (key=="steps" and node_level))
                or not all(isinstance(val,str) and val for val in row[key])
                or len(set(row[key]))!=len(row[key]) for key in ("steps","affected_nodes"))
                or (not node_level and row["step"] not in row["steps"])
                or not set(row["steps"])<=set(definition["step_ids"])
                or row["node"] not in row["affected_nodes"]):
            raise ValueError("Select the actual original steps and affected nodes.")
        registered.add(row["id"])
        local = definition["local"]
        def names(values, pool):
            if not isinstance(values,list):
                raise ValueError("An explicit dependency list is required.")
            resolved = []
            expanded = []
            for key in values:
                if isinstance(key,list):
                    if (len(key)!=2 or any(type(v) is not int for v in key)
                            or not 1<=key[0]<=key[1]<=len(local)):
                        raise ValueError("Select a bounded inclusive range of actual local names.")
                    expanded.extend(range(key[0], key[1]+1))
                else:
                    expanded.append(key)
                if len(expanded)>len(pool):
                    raise ValueError("Too many dependency selectors.")
            for key in expanded:
                if type(key) is int and 1<=key<=len(local):
                    key=local[key-1]
                if not isinstance(key,str) or key not in pool or key in resolved:
                    raise ValueError("Choose distinct actual compiled dependency names.")
                resolved.append(key)
            return resolved
        added = names(row["added"], local + definition["other_project_names"])
        allowed = names(row["allowed"], local)
        if set(added)&set(allowed) or not set(local)<=set(added+allowed):
            raise ValueError("Account for each local declaration exactly once or supply the full candidate.")
        value["repairs"].append({k:v for k,v in row.items() if k not in ("added","allowed")} |
            {"original_source":None, "original_goal":None, "revised_source":definition.get("revised_source"), "translation_before":None,
             "original_certificate":None,"added_lemmas":added, "allowed_dependencies":allowed,
             "revised_proof":definition["proof"], "revised_goal":definition["statement"]})
    return value


def proposal(rows):
    folder = Path(__file__).resolve().parent
    plan = json.loads((folder/"proof-route-focus.json").read_text(encoding="utf-8"))
    value = expand(plan, (folder/"candidate-template.json").read_bytes(), rows)
    path = folder/"route-candidate.json"
    if path.is_symlink():
        raise ValueError("Use a regular file in the assigned workspace.")
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return path.name
