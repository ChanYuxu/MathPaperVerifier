"""One mechanically computed list of open author bindings, scoped to the current task."""
from pathlib import Path
import sys

from ..core.batches import paper_layout
from ..core.contracts import digest, require, write_json, digest_without
from ..core.files import inside, read_json_at
from ..core.policy import data, unique
from . import author_index
from .evidence_work import plan_for
from .finish_author import GUIDE
from .preflight import conflicting_witnesses, statement_context_template, universe_advice


def preview_continued(work, source, packet, compiled, active):
    """Find unavailable conclusions across earlier branches before freezing the graph.

    The source edition can be superseded while the draft is open. Do not
    read another edition or issue a review or a submission on this path.
    """
    edition = source["manifest"]["sha256"]
    require(isinstance(packet, dict) and packet.get("inventory_sha256") == edition,
            "The working index refers to another inventory. Read the assigned continuation.")
    inventory = source["result"]["data"]
    plan = read_json_at(work, "evidence-plan.json")
    require(plan["completion"]["provisional"] is True and plan["completion"]["inventory"] == edition
            and digest_without(plan, "basis_sha256")==plan["basis_sha256"],
            "The continuation plan is stale.")
    candidate, receipt = author_index.expand(packet["candidate"], work, inventory)
    missing = outstanding(plan, candidate, inventory, {n["id"] for n in inventory["nodes"]})
    result = {"ok":True, "candidate_phase":"working_draft","compiled":False, "binding":receipt,
              "partial":any(missing.values()), "missing_counts":{k:len(v) for k,v in missing.items()}}
    if compiled:
        from .evidence_diagnostics import inspect
        require(candidate["mappings"], "Select at least one mapped statement before tracing dependencies.")
        result.update(inspect(work, inventory, candidate, plan, cancelled=lambda: not active()))
    require(active(), "The working author has stopped. Discard the draft preflight.")
    return {**result, "advisory_only":True, "acceptance_inherited":False, "publication":False}


def outstanding(plan, candidate, inventory, targets):
    nodes = unique(candidate.get("mappings", []),"node")
    goals = unique(candidate.get("local_goals", []))
    checks = unique(candidate.get("local_checks", []))
    steps = {(s["node"],s["step"]) for s in candidate.get("proof_steps", [])}
    owners = {n["key"]:n["id"] for n in plan["nodes"]}
    names = {n["id"]:n["key"] for n in plan["goals"]}
    premises = {p["id"]:p["key"] for p in plan["premises"]}
    bound = {(r["id"],p["id"]) for r in candidate.get("local_contexts",[])
             for p in r["premises"] if p["mode"]=="established" and p.get("certificate")}
    return {"statements":[n["key"] for n in plan["nodes"] if not nodes.get(n["id"],{}).get("statement")],
            "construction_objects":[n["key"] for n in plan["nodes"] if n["kind"]=="construction"
                                    and (not nodes.get(n["id"],{}).get("construction")
                                    or nodes[n["id"]]["construction"] == nodes[n["id"]].get("statement"))],
            "node_proofs":[n["key"] for n in plan["nodes"] if n["kind"]!="definition"
                           and not nodes.get(n["id"],{}).get("proof")],
            "goal_names":[g["key"] for g in plan["goals"] if not goals.get(g["id"],{}).get("goal")],
            "goal_proofs":[g["key"] for g in plan["goals"] if not checks.get(g["id"],{}).get("proof")],
            "steps":[s["key"] for s in plan["steps"] if (owners[s["owner"]],s["id"]) not in steps],
            "premise_uses":[[premises[p["id"]],names[r["id"]]] for r in statement_context_template(inventory,targets)
                            for p in r["premises"] if p["mode"]=="open" and (r["id"],p["id"]) not in bound]}


def pending_proof_targets(plan, base, checked):
    """Offer a name only where the template agrees with the compiled, frozen goal."""
    draft = unique(base.get("local_goals", []))
    pending = set(plan["completion"]["goal_proofs"])
    targets = {}
    for goal in plan["goals"]:
        key, iid = goal["key"], goal["id"]
        binding = checked.get("local_bindings", {}).get(iid, {})
        if (key in pending and binding.get("goal") and binding.get("signature")
                and draft.get(iid, {}).get("goal") == binding["goal"]):
            targets[key] = binding["goal"]
    return targets


def local_menu(work, inventory, plan):
    """Give the continuing writer a current alias for each still open local choice."""
    source = work / "reopened-locals.json"
    if not source.is_file():
        return {}
    saved = read_json_at(work, source.name)
    require(saved["current"] == digest(inventory) and saved["acceptance_inherited"] is False
            and saved["explicit_selection_required"] is True,
            "Stale local evidence suggestions.")
    open_items = plan["completion"]
    owners = {n["key"]:n["id"] for n in plan["nodes"]}
    names = {(owners[g["owner"]],g["id"]):g["key"] for g in plan["goals"]
             if g["key"] in open_items["goal_names"]}
    keys = {(owners[s["owner"]],s["id"]):s["key"] for s in plan["steps"] if s["key"] in open_items["steps"]}
    premise_keys = {q["id"]:q["key"] for q in plan["premises"]}
    unbound = {tuple(pair) for pair in open_items.get("premise_uses", [])}
    options = {}
    for row in saved["rows"]:
        owner = row["node"]
        change = {"owner":owner,"changed_fields":row["owner_changes"],"impact":row["impact"]}
        for iid,value in row["goals"].items():
            if key := names.get((owner,iid)):
                require(key not in options, "Repeated local goal offer.")
                options[key] = {**change,"id":iid,"field":"goals","value":value}
        for s in row["steps"]:
            if key := keys.get((owner,s["step"])):
                require(s["node"] == owner and key not in options,"Changed or repeated local inference offer.")
                options[key] = {**change,"id":[owner,s["step"]],"field":"steps","value":s}
        for use in row.get("uses",[]):
            iid, = use["goals"]
            premise = use["premise"]
            first, last = premise_keys.get(premise), names.get((owner,iid))
            if (first,last) not in unbound:
                continue
            key = first + "/" + last
            require(key not in options and last in options, "Ambiguous earlier premise use.")
            options[key] = {"owner":owner,"id":[premise,iid],"field":"premises","value":use}
    if options:
        write_json(work/"prior-section.json", {"advisory_only":True,"acceptance_inherited":False,
                   "explicit_selection_required":True,"previous_inventory":saved["previous"],
                   "current_assignment":plan["basis_sha256"],"options":options})
    return options


def prepare(context, task, request):
    work = context.work
    provisional = bool(task.options.get("resume_unfinished") and task.role=="working_draft")
    if not provisional and (task.role not in {"statements","proofs"} or not (
                            task.options.get("paper_batch") or task.options.get("candidate_only"))
                            or request.get("lean_index")!="lean-index-template.json"):
        return
    inventory = data(context.inputs,"inventory")
    edition = context.inputs["inventory"]["manifest"]["sha256"]
    if provisional:
        targets = {n["id"] for n in inventory["nodes"]}
        if not (work/"continued-index.json").exists():
            write_json(work/"continued-index.json",{"inventory_sha256":edition, "candidate":author_index.starter()})
        source = read_json_at(work, "continued-index.json")
        require(source["inventory_sha256"] == edition,"Stale provisional source index.")
        base = {}
    else:
        targets = set(task.options["target_nodes"])
        base = read_json_at(work, "candidate-template.json")
        require(read_json_at(work, "lean-index-template.json")["base_sha256"] == digest(base),
                "Mismatched author checklist.")
    layout = paper_layout(inventory)
    files = sorted({layout[n["section"]] for n in inventory["nodes"] if n["id"] in targets})
    basis = {"inventory":edition, "template":digest(base), "provisional":provisional}
    plan = plan_for(inventory,files,targets,basis,author_index.starter())
    plan["completion"] = {**basis,**outstanding(plan,base,inventory,targets)}
    if task.role == "proofs" and "interface_checks" in context.inputs:
        fixed = pending_proof_targets(plan, base, data(context.inputs,"interface_checks"))
        if fixed:
            plan["proof_targets"] = fixed
            request["instructions"] += (
                "\nFor proof_targets use b.prove_goal('G3','Name.ofProof') with the actual assigned G key. "
                "This preserves the frozen Lean proposition. Do not replace it by the name of its proof. "
                "The compiler still checks the proof against the original proposition.")
    plan["basis_sha256"] = digest_without(plan, "basis_sha256")
    if base.get("mappings"):
        advice = universe_advice(inside(work,"project"), base)
        conflicts = conflicting_witnesses(base["mappings"])
        if advice or conflicts:
            write_json(work/"first-delivery-checks.json", {"conflicting_witnesses": conflicts, "scope": advice})
            request["first_delivery_checks"] = {"file": "first-delivery-checks.json",
                "conflicting_witnesses": len(conflicts), "fixed_binders": len(advice.get("fixed_type_binders", []))}
            request["instructions"] += (
                "\nCheck first-delivery-checks.json before compiling. Separate each construction from its "
                "specification and check the indicated binders against the source. Universe hints are advisory.")
    catalog = author_index.catalogue(inside(work,"project"))
    symbols = {name:{key:rows[0][key] for key in ("file","start_line","end_line","kind")}
               for name,rows in catalog.items() if len(rows)==1}
    if task.role == "proofs" and plan["completion"].get("premise_uses"):
        request["instructions"] += (
            "\nBefore the first candidate build run python3 mpv_finish.py --open-premises or "
            "b.open_premises(*keys) to group the outstanding uses by premise. Each non-deferred use in "
            "a positive proof must be established in its own context. Reuse a proved fact across listed "
            "uses only after checking each. A clean Lean build alone cannot resolve an open premise.")
    write_json(work/"lead-symbols.json",symbols)
    write_json(work/"evidence-plan.json",plan)
    for name, original in (("mpv_bind.py","evidence_author.py"),("mpv_finish.py","finish_author.py")):
        (work/name).write_bytes(Path(__file__).with_name(original).read_bytes())
    available = {k: len(v) for k,v in plan["completion"].items() if isinstance(v,list)}
    request["author_bindings"] = {"file":"evidence-plan.json","aliases":"mpv_finish.py",
                                  "before_selections":available,"provisional":provisional}
    request["instructions"] += "\n" + GUIDE
    if context.config.get("execution") == "external" and task.role in {"statements", "proofs"}:
        from .existing_evidence import offer
        offer(context, request, plan, catalog, proof=task.role=="proofs")
    if not provisional:
        from .interrupted_statement import offer
        offer(context, task, plan, request)
    if not provisional and (history := context.config.get("rework")):
        from ..core.author_transfer import revision_focus
        focus = revision_focus(plan, history)
        write_json(work/"repair-focus.json", focus)
        request["repair_focus"] = {"file": "repair-focus.json", "sha256": digest(focus)}
        request["instructions"] += (
            "\nRead b.returned() even when remaining() is empty. Match each R key to its original event and "
            "peer evidence, including unscoped notices. b.returned('N2') locates that owner's existing bindings. "
            "Edit Lean and only the changed selections. Recheck all affected steps and premise uses.")
        if task.role == "statements":
            request["instructions"] += (
                " If also submitting the complete corrected proof, use b.save(proof_answers=answers) with a "
                "nonempty mathematical response per R key, giving the corrected reasoning and Lean location. "
                "Submit candidate.json. This is a new proof submission and never a review verdict. If any proof "
                "is unresolved, omit proof_answers and keep its author turn.")
    if options := local_menu(work,inventory,plan):
        request["isolated_draft_choices"] = {"file":"prior-section.json","keys":sorted(options)}
        request["instructions"] += (
            "\nFor an individually unchanged local goal or step of a changed item, inspect isolated_draft_choices. "
            "Read its changed_fields, impact, the new owner, premises, Lean and source before selecting. "
            "Only after checking each choice call b.reconsider('G2','S9') with your selected aliases. "
            "A P4/G2 option covers only that earlier premise use. Inspect its G2 changes, check the certificate "
            "against the exact new context and opt in separately with b.reconsider('P4/G2') after choosing G2. "
            "No item is selected by default. Bind the statement and proof separately, update changed "
            "locations and run the full compiled preflight. These are suggestions only, with no approvals.")
    if provisional:
        if "primary_draft" in context.inputs and "intake" in context.inputs:
            from .lean_registry import FILE, offer
            # Reconcile before the next review, independently of any later
            # complaint. The continuing writer already owns this draft.
            offer(context, inventory, [], set())
            if (work/FILE).is_file():
                request["lean_registry"] = FILE
                request["instructions"] += (
                    "\nCompare unchecked_steps with the source and the current local targets. "
                    "Report missing obligations separately. A step need not require its own local "
                    "check. Keep working-statements.json current even when returning a source defect.")
        cmd = [sys.executable,str(Path(__file__).resolve().parents[3]/"run.py"),
               "preflight-lean-candidate",str(context.run),context.attempt]
        request["lean_dependency_preflight"] = {"command":[*cmd,"--compiled-dependencies"],
                                                "append":"working-statements.json"}
        request["instructions"] += (
            "\nAfter filling bindings, b.save(compiled=True) traces the current cross-section dependency paths "
            "in your provisional index. Resolve any unavailable conclusions and invalid step locations early. "
            "Author diagnostics do not close obligations or transfer acceptance.")
    context.emit("author_binding_menu",request["author_bindings"])
