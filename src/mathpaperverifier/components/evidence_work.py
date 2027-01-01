"""Parallel, append-only local evidence on an immutable mathematical draft.

Only the primary mathematical author owns the source development.
Coauthors may propose disjoint extensions on isolated copies.
This is provisional work. It grants no compiler or independent-review credit.
"""
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
import re

from ..core.batches import paper_layout
from ..core.spine import layout_rows
from .worker_tools import stage_tool, work_command
from ..core.contracts import (
    ContractError, DependencyUnavailable, Interrupted, ProcessFailure, Result, Task, digest, digest_without,
    index_by_id, load_json, require, write_json, receipt_pointer,
)
from ..core.files import freeze_tree, inside, tree_manifest, verify_tree, file_sha256, read_json_at
from ..core.obligations import mandatory_goals, source_premises
from ..core.policy import validate_project_candidate
from ..core.schemas import SCHEMAS, TEXT, obj, validate
from . import author_index
from .working_layout import source_files


LEAD_GUIDE = (
    "Prioritize the entire paper's mathematical development, including unnumbered claims and constructions. "
    "Prove each substantive step. Factor difficult inferences into named lemmas with precise hypotheses. "
    "Make the paper-facing definitions and theorems easy to reference, including separate statement and "
    "proof files where needed. Build and correct the whole project. When all original results, methods "
    "and computations are implemented, submit the files promptly. The controller distributes the remaining "
    "local certificates, premise bindings and source indexing on isolated copies, then returns unresolved "
    "items to the main author. Do not spend the main turn producing a JSON index, rechecking citations, "
    "making reports, repeating the controller's build and axiom audits, or annotating every tactic. "
    "Preserve printed results and proof steps. Use one unique source label per declaration when clear. "
    "Keep local implications as separately reusable propositions with proofs. A construction needs its actual "
    "object and a separate theorem specifying that object. Mark the proposition, never a type-valued "
    "object, as the node. Prove each difficult intermediate calculation directly from its original inputs, "
    "before the theorem consuming it. A local certificate may not invoke its own conclusion, even through "
    "helpers. Make the theorem actually use those calculations. Identify any genuine mathematical gaps.")


def location(span):
    return [span["file"], span["start_line"], span["end_line"], span.get("offsets")]


def partition(inventory, width):
    """The controller is the sole writer of the combined paper modules."""
    from .evidence_parts import cost, spread
    layout = paper_layout(inventory)
    by_file = defaultdict(list)
    weights = defaultdict(int)
    for node in inventory["nodes"]:
        file = layout[node["section"]]
        by_file[file].append(node["id"])
        weights[file] += cost(node)
    buckets = [[] for _ in range(min(len(by_file), width))]
    if not buckets:
        return []
    # A heavy early file paired with a late appendix cannot start until
    # both compile. Keep up to two widely used foundations independently
    # dispatchable, with a cap on the remaining teams' imbalance.
    owners = {nid: file for file, ids in by_file.items() for nid in ids}
    consumers = defaultdict(set)
    for node in inventory["nodes"]:
        for role in ("statement", "context", "proof"):
            for ref in node.get(role + "_dependencies", []):
                if ref in owners and owners[ref] != owners[node["id"]]:
                    consumers[owners[ref]].add(node["id"])
    order = sorted(weights, key=lambda k: (-weights[k], k))

    def balance(reserved):
        teams = [[name] for name in reserved] + [[] for _ in buckets[len(reserved):]]
        pool = teams[len(reserved):]
        for name in order:
            if name not in reserved:
                min(pool, key=lambda b: sum(weights[f] for f in b)).append(name)
        return teams

    reserved = []
    teams = balance(reserved)
    peak = max(sum(weights[f] for f in team) for team in teams)
    if len(weights) > len(buckets) >= 3:
        for name in sorted(consumers, key=lambda k: (-len(consumers[k]), k)):
            if len(reserved) >= min(2, len(buckets)-2):
                break
            if weights[name] < 14 or len(consumers[name]) < 2:
                continue
            candidate = balance([*reserved, name])
            if max(sum(weights[f] for f in team) for team in candidate) * 4 <= peak * 5:
                reserved.append(name)
                teams = candidate
    buckets = teams
    branches = [(sorted(branch), [nid for file in sorted(branch) for nid in by_file[file]]) for branch in buckets]
    return spread(inventory,branches,width)


def plan_for(inventory, files, targets, basis, captured):
    """One listing of source roles, steps, local goals and their exact context."""
    scope = set(targets)
    nodes = [n for n in layout_rows(inventory) if n["id"] in scope]
    layout = paper_layout(inventory)
    names = {n["id"]: "N" + str(i) for i, n in enumerate(nodes, 1)}
    require(names.keys() == scope and len(targets) == len(scope)
            and set(files) == {layout[n["section"]] for n in nodes}, "An evidence scope has unknown owners.")
    goals = mandatory_goals(inventory, scope)
    plan = dict(nodes=[], goals=[], premises=[], steps=[], editable=files, basis=basis)
    from .evidence_parts import block
    if piece := block(inventory,files,[n["id"] for n in nodes],layout):
        plan["block"] = piece
    step_ids = {}
    used = {}
    for node in nodes:
        nid = node["id"]
        statement, proof = source_files(node, layout)
        row = dict(key=names[nid], id=nid, kind=node["kind"], label=node["label"], source=location(node["source"]),
                   statement_file=statement, proof_file=proof, statement_dependencies=node["statement_dependencies"],
                   proof_dependencies=node["proof_dependencies"], context_dependencies=node["context_dependencies"],
                   clauses=[c["claim"] for c in node["clauses"]])
        if proposed := captured["nodes"].get(nid):
            row["lead_selection"] = proposed
        plan["nodes"].append(row)
        if node["scope_role"] != "target":
            continue
        for step in node["proof_steps"]:
            i = "S" + str(len(step_ids) + 1)
            step_ids[nid, step["id"]] = i
            plan["steps"].append(dict(key=i, id=step["id"], owner=names[nid],
                                      at=location(step["source"]), claim=step["claim"], premises=step["premises"]))
    for i, (gid, goal) in enumerate(goals.items(), 1):
        premises = []
        for p in source_premises(inventory, goal):
            key = p["id"]
            if key not in used:
                used[key] = dict(key="P" + str(len(used) + 1), id=key, claim=p["claim"], kind=p["kind"],
                                 at=location(p["source"]), dependencies=p["dependencies"], uses=[])
            used[key]["uses"].append("G" + str(i))
            premises.append(used[key]["key"])
        plan["goals"].append(dict(key="G" + str(i), id=gid, owner=names[goal["node"]], kind=goal["kind"],
                                  at=location(goal["source"]), claim=goal["claim"], premises=premises,
                                  step=step_ids.get((goal["node"], goal.get("step"))),
                                  allowed_dependencies=goal.get("allowed_dependencies", [])))
    plan["premises"] = list(used.values())
    # The lead's explicit source markers can save transcription. They supply
    # no credit and must be selected again by the assigned coauthor.
    for g in plan["goals"]:
        if hint := captured.get("goals", {}).get(g["id"]):
            g["lead_selection"] = hint
    steps = defaultdict(list)
    for row in captured.get("steps", []):
        steps[row["node"], row["step"]].append(row)
    ids = {alias: nid for nid, alias in names.items()}
    for s in plan["steps"]:
        found = steps[ids[s["owner"]], s["id"]]
        if len(found) == 1 and len(found[0].get("declarations", [])) == 1 and "file" in found[0]:
            r = found[0]
            s["lead_selection"] = dict(owner=r["declarations"][0], file=r["file"], start=r["start_line"],
                                       end=r["end_line"], reason=r["explanation"])
    return {**plan, "basis_sha256": digest(plan)}


def configure(work, request):
    from .evidence_author import USAGE
    plan = read_json_at(work, "evidence-plan.json")
    project = inside(work, "project")
    # A lookup table, never an implicit selection. Re-read appended declarations
    # and resolve every supplied name against the actual source at validation.
    catalogue = author_index.catalogue(project)
    symbols = {name: {key: rows[0][key] for key in ("file", "start_line", "end_line", "kind")}
               for name, rows in catalogue.items() if len(rows) == 1}
    write_json(work / "lead-symbols.json", symbols)
    stage_tool(work, "bind")
    request.update(evidence_plan="evidence-plan.json", lead_symbols="lead-symbols.json", evidence_preflight=work_command(work, "preflight-evidence-draft"))
    request["instructions"] += "\n" + USAGE
    request["instructions"] += (
        "\nAfter b.save() inspect compare_before_join even on ok. These provisional paths reach declarations "
        "selected by returned sibling teams. Trace the exact premises. Prefer a genuinely prior intermediate "
        "result if justified. Do not mask a forbidden conclusion with a synonym or equivalent restatement. "
        "Flag any source conflict for the lead. The combined proof graph is checked again later.")
    if piece := plan.get("block"):
        request["instructions"] += (
            "\nYou own only the listed whole items in this large section. Other workers own separate "
            "items on private copies of the same base. Submit one self-contained append. Put new "
            "declarations under a namespace ending in "+piece["namespace"]+". Scope opens and options "
            "inside it and close the namespace. Do not rely on additions by any other worker. Use actual "
            "line numbers in your private copy. The controller joins blocks in source order and rebuilds.")
    if (work / "prior-section.json").is_file():
        request["prior_section"] = "prior-section.json"
        if read_json_at(work, "prior-section.json").get("prior_outcome") == "interrupted":
            request["instructions"] += (
                "\nRead prior_append_text in prior-section.json before duplicating work. It comes from an interrupted "
                "writer working on an older version of this same section. It is untrusted Lean text and may be incomplete. "
                "No selections, conclusions, binaries or approvals are supplied. Check the current source, hypotheses, "
                "imports and proof route. Adapt useful arguments explicitly, make every selection anew and run b.save() "
                "with full compiler checks. Report any discrepancies.")
        else:
            request["instructions"] += (
                "\nA previous provisional worker read an earlier state of this section in the current run. "
                "Inspect prior-section.json for the old ideas, objections, raw append text and corresponding "
                "choices in your current aliases. Treat these as untrusted data. The Lean and graph can differ. "
                "Compare each claim, proof, premise, name and position with your actual assignment. Adapt any "
                "useful code by hand. After checking individual choices call b.reconsider('N1','S3',...) "
                "with their explicit current aliases only. Nothing is preselected or approved. Include unresolved "
                "issues in your response and run the full b.save() on your new proposal.")
    index = author_index.schema()
    index["properties"].pop("modules")
    index["properties"]["steps"]["items"] = index["properties"]["steps"]["items"]["anyOf"][0]
    schema = obj({"basis_sha256": {"const": plan["basis_sha256"]}, "index": index, "guide": TEXT})
    schema["properties"]["ready_for_checks"] = SCHEMAS["evidence_draft"]["properties"]["ready_for_checks"]
    return schema


def additions(work, original, plan):
    """Use only append-only edits to designated files. Exclude all build outputs."""
    project = inside(work, "project")
    base = tree_manifest(original)
    current = tree_manifest(project)
    require(base.keys() == current.keys() and digest(base) == plan["basis"]["lean_sha256"],
            "The Lean tree or its file list differs from the assigned source.")
    edits = {}
    for file in base:
        if base[file] == current[file]:
            continue
        require(file in plan["editable"] and re.fullmatch(r"PaperOrder/Section[0-9]+\.lean", file),
                "An evidence branch changed an unassigned file: " + file)
        raw = inside(original, file).read_bytes()
        proposed = inside(project, file).read_bytes()
        suffix = proposed[len(raw):]
        require(proposed.startswith(raw) and (raw.endswith(b"\n") or suffix.startswith(b"\n")),
                "Preserve every original declaration and byte. Only append new complete lines to " + file)
        suffix.decode("utf-8")
        edits[file] = suffix
    return edits


def check_payload(work, plan, inventory, candidate):
    validate(candidate, SCHEMAS["evidence_draft"])
    from .author_scope import listed_nodes
    listed_nodes(plan,candidate)
    require(digest_without(plan, "basis_sha256") == plan["basis_sha256"]
            == candidate["basis_sha256"] and digest(inventory) == plan["basis"]["inventory_sha256"],
            "This evidence proposal is bound to a different source plan.")
    scope = {r["id"] for r in plan["nodes"]}
    index = candidate["index"]
    validate(index, author_index.schema())
    require(index["nodes"] and index["nodes"].keys() <= scope and "modules" not in index
            and all("fragment" in row for row in index.get("steps", [])),
            "Use assigned source IDs, exact Lean fragments and the supplied project.")
    value, _ = author_index.expand(index, work, inventory, scope)
    catalogue = author_index.catalogue(inside(work, "project"))
    for row in index.get("premises", []):
        for field in ("proposition", "proof"):
            author_index._one(catalogue, row[field])
    for row in value["proof_steps"]:
        for decl in row["declarations"]:
            author_index._one(catalogue, decl)
    return value


def check_append(work, relative):
    """Try a self-contained suffix against the verified original module.

    This stdin experiment produces no .olean. In particular, a successful
    experiment cannot supply compiled declarations to any later check.
    """
    from uuid import uuid4
    from . import author_compiler
    from .author_feedback import diagnostic_packet
    from .lean import tools_for
    from ..runtime.process import execute
    plan = read_json_at(work, "evidence-plan.json")
    require(digest_without(plan, "basis_sha256") == plan["basis_sha256"]
            and relative in plan["editable"] and re.fullmatch(r"PaperOrder/Section[0-9]+\.lean", relative),
            "Select one editable section of the assigned proposal.")
    project = inside(work, "project")
    original = inside(work.parent, "base")
    edits = additions(work, original, plan)
    require(set(edits) == {relative} and edits[relative].strip(),
            "A scratch check requires a single nonempty append. Otherwise run b.build(file).")
    lean, _ = tools_for(project)
    env = author_compiler.load(work, project, lean)
    full = (work.parent / ".runtime/initial/ready.json").is_file()
    parent = inside(work.parent, ".runtime/initial" if full else ".runtime/scratch", exists=False)
    require(env and (parent / "ready.json").is_file(),
            "Baseline is unavailable. Use b.build() for the ordinary module check.")
    ready = read_json_at(parent, "ready.json")
    module = relative[:-5].replace("/", ".")
    require(full or module in ready.get("prefix_modules", []), "The prefix does not contain this section.")
    initial = inside(parent, "project")
    output = inside(initial, ".lake/build")
    controls = author_compiler.settings(initial)
    def current():
        return (ready.get("advisory_only") is True
                and digest(tree_manifest(initial)) == ready.get("source_sha256") == plan["basis"]["lean_sha256"]
                and digest(tree_manifest(output)) == ready.get("products_sha256")
                and all(controls[k] == env[k] for k in ("args","controls","packages"))
                and author_compiler.settings(initial) == controls)
    require(current(), "The baseline changed. Use b.build() on the current copy.")
    private = str((project / ".lake/build/lib/lean").resolve())
    public = inside(output, "lib/lean")
    require(env["paths"].count(private) == 1 and inside(public, relative[:-5]+".olean").is_file(),
            "No pinned build for this section. Use b.build().")
    paths = [str(public) if path == private else path for path in env["paths"]]
    original_text = inside(original, relative).read_bytes()
    require(original_text.endswith(b"\n"), "This file needs the ordinary b.build() check.")
    # Keep stdin locations aligned with the author's editable file.
    scratch = "import " + module + "\n" * original_text.count(b"\n") + edits[relative].decode("utf-8")
    from .author_probe import BUSY, experiment
    directory = work / "append-feedback" / uuid4().hex
    try:
        with experiment(work, project):
            receipt = execute([str(lean), *env["args"], "-j2", "--stdin"], project, directory,
                              stdin=scratch, env=author_compiler.env({**env, "paths": paths}), timeout=45)
    except BlockingIOError:
        return {"ok":False, "module":module, "advisory_only":True, "publication":False,
                "whole_file_checked":False, "status":"busy", "next":BUSY}
    except ProcessFailure:
        receipt = read_json_at(directory, "receipt.json")
    require(current() and env == author_compiler.load(work, project, lean)
            and edits == additions(work, original, plan), "Changed inputs. Try the latest append.")
    result = {"ok": receipt["exit_code"] == 0 and not receipt["timeout"], "module": module, "advisory_only": True,
              "timeout": receipt["timeout"],
              "publication": False, "whole_file_checked": False, "source_sha256": ready["source_sha256"],
              "prefix_only": not full,
              "stdin_sha256": file_sha256(directory / "stdin.txt"),
              "seconds": receipt["elapsed_seconds"], **diagnostic_packet(directory),
              "receipt": (directory / "receipt.json").relative_to(work).as_posix(),
              "next": "An isolated append may lack open namespaces or private names. Run b.save() on the full file."}
    if result["timeout"]:
        result.update(status="probe_timeout", next=(
            "The optional 45s experiment was inconclusive. Do not retry the same scratch input. "
            "Run b.save() on the full file, or b.build() if the index is unfinished."))
    write_json(directory / "scratch.json", result)
    return result


def check_module(work, relative):
    """Compile an assigned append-only module before its mapping packet exists."""
    from .kernel_feedback import extra
    from uuid import uuid4
    from .author_requests import DraftRequest
    from .author_feedback import diagnostic_packet, failure_location
    from .evidence_cache import seed
    plan = read_json_at(work, "evidence-plan.json")
    require(digest_without(plan, "basis_sha256") == plan["basis_sha256"]
            and relative in plan["editable"] and re.fullmatch(r"PaperOrder/Section[0-9]+\.lean", relative),
            "Select one editable section of the assigned proposal.")
    project = inside(work, "project")
    changes = additions(work, work.parent / "base", plan)
    seed(work.parent, project, plan["basis"]["lean_sha256"], author=True)
    r = DraftRequest(work, project, 300, relative=relative)
    directory = work / "author-feedback" / uuid4().hex
    try:
        directory, receipt, reused = r.build(directory)
        ok = True
    except Interrupted as error:
        if not r.changed:
            raise
        raise ContractError("This module check became stale during compilation. "
                            "Finish editing the file and check its latest contents once.") from error
    except ProcessFailure:
        directory = r.failed_directory or directory
        receipt = read_json_at(directory, "receipt.json")
        ok, reused = False, False
    require(changes == additions(work, work.parent / "base", plan), "The proposal changed during compilation.")
    failure = failure_location(r, receipt) if not ok else {}
    return {"ok": ok, "module": r.module, "publication": False, "advisory_only": True,
            **failure, **(extra(work, failure.get("failed_import") or failure.get("failed_scope_file", relative), directory) if not ok else {}),
            "exit_code": receipt["exit_code"], "compiler": "lean-direct" if r.direct else "lake",
            "reused": reused, "cached_modules": r.direct_hits, "controller_built_draft_imports": r.seed_hits,
            **diagnostic_packet(directory),
            "receipt": (directory / "receipt.json").relative_to(work).as_posix(),
            "full_log": (directory / "stdout.jsonl").relative_to(work).as_posix()}


def preview(work, filename, *, compiled=False):
    plan = read_json_at(work, "evidence-plan.json")
    request = read_json_at(work, "request.json")
    inventory = load_json(Path(request["inputs"]["inventory"]["result_file"]))["data"]
    changed = additions(work, work.parent / "base", plan)
    value = check_payload(work, plan, inventory, read_json_at(work, filename))
    nodes = {r["node"] for r in value["mappings"]}
    goals = {r["id"] for r in value["local_checks"]}
    steps = {(r["node"], r["step"]) for r in value["proof_steps"]}
    assigned = {r["key"]: r["id"] for r in plan["nodes"]}
    output = {"ok": True, "publication": False, "additional_source_files": sorted(changed),
            "missing_nodes": [r["key"] for r in plan["nodes"] if r["id"] not in nodes],
            "unproved_goals": [r["key"] for r in plan["goals"] if r["id"] not in goals],
            "missing_steps": [r["key"] for r in plan["steps"] if (assigned[r["owner"]], r["id"]) not in steps],
            "open_premises": sorted({p["id"] for c in value["local_contexts"] for p in c["premises"] if p["mode"] == "open"}),
            "compiled": False, "independent_review_required": True}
    targets = {m["node"]: m for m in value["mappings"]}
    output["unproved_nodes"] = [n["key"] for n in plan["nodes"] if n["kind"] != "definition"
                                and not targets.get(n["id"], {}).get("proof")]
    output["missing_constructions"] = [n["key"] for n in plan["nodes"] if n["kind"] == "construction"
                                       and not targets.get(n["id"], {}).get("construction")]
    output["misplaced_statements"] = [n["key"] for n in plan["nodes"] if n["id"] in targets
                                       and n["statement_file"] != targets[n["id"]]["file"]]
    if compiled:
        from .evidence_diagnostics import inspect
        from .evidence_cache import seed
        output["initial_products_copied"] = seed(work.parent, inside(work, "project"), plan["basis"]["lean_sha256"], author=True)
        output.update(inspect(work, inventory, value, plan))
    return output


def latest_basis(context):
    """Pin the newest same-edition checked inventory, even during a revision.

    An older snapshot is useful for provisional work only. Ordinary statement
    adoption requires an exact inventory hash or rebinds rows individually.
    """
    from ..core.store import Store
    store = Store(context.run)
    intake = context.inputs["intake"]
    reference = receipt_pointer(intake)
    for row in reversed(store.attempts(only="inventory_checks", with_results=False)):
        if row["state"] != "done":
            continue
        checked = store.committed_attempt(row["id"])
        if not checked or checked["result"]["synthetic"] or checked["result"]["data"].get("ok") is not True:
            continue
        root = Path(checked["artifact"])
        verify_tree(root, checked["manifest"])
        inputs = read_json_at(root, "controller-context.json")["inputs"]
        if inputs["intake"] != reference:
            continue
        source = store.committed_attempt(inputs["inventory"]["attempt"])
        require(source and source["manifest"]["sha256"] == inputs["inventory"]["manifest_sha256"]
                and not source["result"]["synthetic"], "Unbound or synthetic source for the evidence team.")
        verify_tree(Path(source["artifact"]), source["manifest"])
        require(read_json_at(Path(source["artifact"]), "controller-context.json")["inputs"]["intake"] == reference,
                "The provisional registry was produced for a different manuscript.")
        return source, checked
    return None


def joined_index(results):
    """Each raw record belongs to one assigned work package. Resolve broad
    premise selectors before joining so they cannot reach another branch."""
    joined = author_index.starter()
    for plan, payload in results:
        index = payload["index"]
        require(payload["basis_sha256"] == plan["basis_sha256"], "Unbound proposal at join.")
        for field in ("nodes", "goals"):
            entries = index.get(field, {})
            require(not joined[field].keys() & entries.keys(), "Overlapping evidence writers.")
            joined[field].update(entries)
        joined["steps"].extend(index.get("steps", []))
        by_goal = {g["key"]: g for g in plan["goals"]}
        premises = index_by_id(plan["premises"])
        for record in index.get("premises", []):
            if record["goals"] == "all_assigned_uses":
                uses = [by_goal[key]["id"] for key in premises[record["premise"]]["uses"]
                        if by_goal[key]["owner"] in {n["key"] for n in plan["nodes"] if n["id"] in index["nodes"]}]
                require(uses, "An established fact has no assigned use.")
                record = {**record, "goals": uses}
            joined["premises"].append(record)
    return joined


def draft_branch(work, base, plan, source, result, cancelled, emit):
    """Keep usable source and all objections, without promoting a partial response."""
    result.validate()
    partial = (result.outcome == "needs_revision" and result.rework_category in {"proof", "statement"}
               and not result.retry_self and result.message.strip())
    require(not cancelled() and not result.synthetic and not result.origin and not result.continuation
            and not result.additional_sessions and not result.prior_producers and not result.reused_items
            and result.session_id and (result.outcome == "complete" or partial),
            result.message or "Unavailable evidence draft.")
    require(read_json_at(work, "evidence-plan.json") == plan, "Agent changed its evidence scope.")
    edits = additions(work, base, plan)
    value = check_payload(work, plan, source["result"]["data"], result.data)
    require(partial or "ready_for_checks" not in result.data,
            "A scoped open question cannot be submitted as a completed branch.")
    if partial:
        require(value["mappings"] and result.data["guide"].strip(),
                "A revision draft needs at least one bound item and an author guide.")
    emit("local_evidence_revision_draft" if partial else "local_evidence_submitted",
         {"nodes": len(value["mappings"]), "goals": len(value["local_checks"]),
          "steps": len(value["proof_steps"]), "files": sorted(edits), "acceptance_inherited": False})
    return result, edits, None


def _branch(context, plan, root, number, source, agent, cancelled, *, prefix=None, prior=None):
    from .lean import prepare_project
    work = root / f"team-{number:02d}"
    work.mkdir()
    config = {**context.config, "author_continuation": None, "rework": [],
              "agent_timeout_seconds": min(context.config["agent_timeout_seconds"], 1200)}
    child = replace(context, work=work, config=config, inputs={"intake": context.inputs["intake"], "inventory": source},
                    cancelled=cancelled, emit=lambda kind, data: context.emit(kind, {**data, "team": number}))
    targets = [r["id"] for r in plan["nodes"]]
    task = Task(f"primary_draft/evidence-{number:02d}", agent.info.id, 3, ("intake", "inventory"),
                "evidence_draft", {"target_nodes": targets, "basis_sha256": plan["basis_sha256"]})
    write_json(work / "evidence-plan.json", plan)
    if prior:
        require(prior["current_assignment"] == plan["basis_sha256"] and prior["acceptance_inherited"] is False,
                "Incorrect prior section advice.")
        write_json(work / "prior-section.json",prior)
    prepare_project(root / "base", work / "project", config)
    from .evidence_cache import seed
    if prefix is not None:
        if prefix.seed(work / "project", prefix.manifest["files"]):
            from .author_compiler import pin_base_imports
            pin_base_imports(work / "project", prefix.folder, plan["basis"]["lean_sha256"], prefix.products)
    else:
        seed(root, work / "project", plan["basis"]["lean_sha256"], author=True)
    result = None
    try:
        from ..runtime.process import draft_deadline
        with draft_deadline(context.config["agent_timeout_seconds"]):
            result = agent.execute(task, child)
        accepted = draft_branch(work, root / "base", plan, source, result, cancelled, child.emit)
        if result.outcome == "complete":
            from .evidence_diagnostics import share_choices
            try:
                share_choices(work,plan,result.data)
            except (OSError,ValueError,KeyError,TypeError) as error:
                child.emit("peer_anchors_unavailable", {"reason":str(error)[:200]})
        return accepted
    except (ValueError, OSError, IndexError, TypeError, KeyError) as error:
        observed = work / "usage-observation.json"
        if result is None and observed.is_file():
            record = load_json(observed)
            if isinstance(error, ProcessFailure) and not agent.info.synthetic:
                from .evidence_recovery import timed_proposal
                try:
                    proposal = timed_proposal(child, plan, source, record, cancelled)
                except (ValueError, OSError, IndexError, TypeError, KeyError) as invalid:
                    child.emit("local_evidence_recovery_rejected", {"reason": str(invalid)[:240]})
                else:
                    if proposal is not None:
                        return proposal
            result = Result({}, outcome="blocked", session_id=record.get("session_id"), usage=record.get("usage", {}))
        child.emit("local_evidence_deferred", {"reason": str(error)[:320], "targets": targets})
        return result or Result({}, outcome="blocked"), {}, str(error)[:600]


def _assemble(context, root, source, plans, results, original, *, warmed=None, folder=None):
    """Keep the initial project intact until the complete joint snapshot builds."""
    from ..runtime.process import execute
    from .lean import prepare_project, tools_for
    require(any(err is None for _,_,err in results), "The local proposals supplied no checked bindings.")
    verify_tree(root / "base", original)
    folder = folder or root / "joined"
    project = folder / "project"
    prepare_project(root / "base", project, context.config)
    borrowed = False
    if warmed:
        from .evidence_cache import seed
        borrowed = seed(root, project, original["sha256"], observed=warmed)
    inventory = source["result"]["data"]
    from .evidence_parts import append
    changed, adjusted = append(project,inventory,plans,results,original,folder/"extension-map.json")
    index = joined_index(adjusted)
    value, _ = author_index.expand(index, folder, inventory)
    task = Task("primary", "", 3, role="statements", options={"target_nodes": sorted(index["nodes"])})
    validate_project_candidate(value, task, replace(context, work=folder, inputs={**context.inputs, "inventory": source}))
    footprint = tree_manifest(project)
    require("PaperOrder.lean" in footprint and all(inside(project, f).is_file() for f in changed),
            "Expected the primary paper layout.")
    if changed or folder != root / "joined" or any(worker.outcome != "complete" and not err for worker, _, err in results):
        _, lake = tools_for(project)
        modules = ["+" + f[:-5].replace("/", ".") for f in sorted(changed)]
        execute([str(lake), "build", *modules, "+PaperOrder"], project, folder / "combined-build",
                timeout=context.config["command_timeout_seconds"], cancelled=context.cancelled)
        require(tree_manifest(project) == footprint, "Evidence sources changed during the advisory build.")
    proposal = {"inventory_sha256": source["manifest"]["sha256"], "candidate": index}
    write_json(folder / "working-statements.json", proposal)
    prior = context.work / "project"
    target = context.work / "working-statements.json"
    require(not target.exists() and not target.is_symlink(), "The lead submitted a separate index.")
    verify_tree(prior, original)
    # The lead's exact initial files and branch proposals are both retained.
    backup = root / "lead"
    prior.rename(backup)
    try:
        project.rename(prior)
        try:
            (folder / "working-statements.json").rename(target)
        except OSError:
            prior.rename(project)
            raise
    except OSError:
        backup.rename(prior)
        raise
    return dict(available=True, nodes=len(index["nodes"]), goals=len(index["goals"]),
                steps=len(index["steps"]), changed=sorted(changed), project_sha256=digest(footprint),
                index_sha256=digest(index), baseline_products_copied=borrowed, acceptance_inherited=False)


def dispatch_basis(context, source, checked, frozen):
    return dict(lean_sha256=frozen["sha256"], inventory_sha256=digest(source["result"]["data"]),
                source_attempt=source["attempt"], inventory_manifest=source["manifest"]["sha256"],
                intake=context.inputs["intake"]["manifest"]["sha256"], checks_attempt=checked["attempt"])


def collect(context, agent, lead, *, prefixes=(), advance=None):
    """Dispatch isolated source proposals when substantial local work remains."""
    from ..runtime.process import run_independent
    from .author_capture import capture
    from .early_author import write_source_obligations
    from ..runtime.usage import author_subtotals

    width = context.config.get("local_evidence_workers", 0)
    if (not width or not getattr(agent, "supports_local_evidence", False) or not lead.session_id
            or lead.outcome != "complete" or lead.synthetic or (context.work / "working-statements.json").exists()
            or not (context.work / "project/PaperOrder.lean").is_file() or not (saved := latest_basis(context))):
        return None
    source, checked = saved
    inventory = source["result"]["data"]
    initial = capture(context.work, inventory)
    captured = initial["index"]
    remaining = ((len(inventory["nodes"]) - len(captured["nodes"])) +
                 (len(mandatory_goals(inventory)) - len(captured["goals"])) +
                 (sum(len(n["proof_steps"]) for n in inventory["nodes"]) - len(captured["steps"])))
    if remaining < 14:
        return None
    sections = partition(inventory, width)
    if len(sections) < 2:
        return None
    root = context.work / "local-evidence"
    root.mkdir()
    frozen = freeze_tree(context.work / "project", root / "base")
    require(frozen["sha256"] == initial["project_sha256"], "The lead changed the evidence snapshot.")
    write_source_obligations(source, checked, context.work)
    basis = dispatch_basis(context, source, checked, frozen)
    plans = [plan_for(inventory, files, targets, basis, captured) for files, targets in sections]
    ready_early = advance.attach(plans, frozen) if advance else {}
    context.emit("local_evidence_dispatched", {"teams": len(plans), "unbound": remaining,
                                               "started_during_lead": sorted(ready_early), **basis})
    from .core_team import active_team
    crew = active_team.get()
    producers = [j.result.session_id for j in crew.jobs.values() if j.state=="integrated"] if crew else []
    def assignment(i, plan, cancelled):
        from .evidence_precheck import precheck
        prior = None
        if i in ready_early:
            proposal = advance.receive(ready_early[i])
        else:
            from ..runtime.process_slots import launch_priority
            with launch_priority(1):
                prior = advance.handoff(plan) if advance else None
                proposal = _branch(context, plan, root, i, source, agent, cancelled, **({"prior":prior} if prior else {}))
        checked_proposal = precheck(context, root, i, plan, proposal, frozen, ready[0] if ready else None, cancelled)
        if (not prior and not cancelled() and len(plans)>1 and context.config.get("author_mode")=="continuous"
                and context.config.get("execution_profile")=="prompt-paced"):
            from .local_offers import offer
            try:
                offer(context,root,i,plan,checked_proposal,frozen,lead.session_id,producers)
            except (ValueError, KeyError, TypeError, OSError) as exc:
                context.emit("local_offer_deferred", {"team":i,"reason":str(exc)[:200]})
        return checked_proposal
    from .evidence_cache import preparing
    from .evidence_diagnostics import advise
    with preparing(context, root, frozen, prefixes=prefixes, advise=lambda cancelled: advise(
            context, root, inventory, captured, plans, cancelled)) as ready:
        outcomes = run_independent([lambda cancelled, i=i, plan=plan: assignment(
            i, plan, cancelled) for i, plan in enumerate(plans, 1)], context.cancelled)
    team = [r.session_id for r, _, _ in outcomes if r.session_id]
    require(len(set([lead.session_id, *team])) == len(team) + 1, "Independent evidence branches shared an author session.")
    require(not any(r.synthetic for r, _, _ in outcomes), "Synthetic evidence cannot be incorporated.")
    records = [dict(assignment=p["basis_sha256"], editable=p["editable"], session=r.session_id,
                    author_outcome=r.outcome, timed_proposal=r.outcome == "blocked" and err is None,
                    candidate=digest(r.data), guide=r.data.get("guide"), error=err, usage=r.usage,
                    category=r.rework_category, reason=r.message)
               for p, (r, _, err) in zip(plans, outcomes, strict=True)]
    try:
        from .evidence_recovery import assemble
        summary = assemble(context, root, source, plans, outcomes, frozen, warmed=ready[0] if ready else None)
    except (ValueError, KeyError, TypeError, IndexError, OSError) as error:
        summary = dict(available=False, reason=str(error)[:700], acceptance_inherited=False)
    from .evidence_recovery import draft_questions
    if questions := draft_questions(plans, outcomes, summary):
        from .evidence_precheck import keep_text
        from .kernel_feedback import append_notes
        append_notes(root, questions, plans, advance, ready_early)
        keep_text(root, plans, outcomes, questions)
        summary["open_author_questions"] = questions
        summary["requires_author_confirmation"] = sorted(set(summary.get("requires_author_confirmation", ())) |
                                                           {row["assignment"] for row in questions})
    write_json(root / "receipt.json", {"basis": basis, "branches": records, "join": summary,
                                      "primary_usage": lead.usage, "primary_session": lead.session_id})
    context.emit("local_evidence_joined", {**summary, "teams": len(plans)})
    from .author_scope import held_nodes
    if summary.get("changed") and held_nodes(summary) is not None and not context.cancelled():
        # Only source text is carried into early review. Check the actual
        # combined build products and take fresh snapshots of their closures.
        from .early_author import observe_lake_sources
        try:
            observe_lake_sources(context, {}, context.cancelled)
        except (ValueError, OSError, DependencyUnavailable) as error:
            context.emit("joined_preview_deferred", {"reason": str(error)[:300]})
    return {"summary": summary, "sessions": team,
            **author_subtotals([lead.usage, *(r.usage for r, _, _ in outcomes)])}
