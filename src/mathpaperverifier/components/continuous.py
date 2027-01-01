"""Continuous mathematical authorship and read-only background evidence."""
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from ..core.batches import paper_layout
from ..core.spine import layout_rows
from ..runtime.process import background_monitor
from ..core.contracts import ContractError, Result, digest, require, write_json
from ..core.files import freeze_tree, inside, tree_manifest, read_json_at
from ..core.obligations import mandatory_goals
from ..core.policy import data, validate_project_candidate
from ..core.schemas import SCHEMAS, validate
from ..core.store import Store


def active(config):
    return config.get("author_mode") == "continuous" and config.get("execution_profile") == "prompt-paced"


def author_brief(*, delegated=False, author_only=False):
    from .author_capture import guide
    from .principal_claims import instructions
    if author_only:
        return (
            "Own the whole mathematical development. Choose the representations, order and proof methods. "
            "Write the actual statements, constructions and complete proofs in paper-order modules. "
            "Keep common APIs in Support. Test one representative use before expanding siblings. "
            "Where statement and proof differ in location define the proposition in its statement section "
            "and prove it in the proof section. Preserve the manuscript hypotheses, quantifiers, directions, "
            "proof steps and citations. Record gaps, repairs and alternate arguments separately. "
            "Do not treat another proof as verification of the written argument. "
            "No independent registry or review board is expected during this phase. Work continuously. "
            "Batch library searches with lean_libraries.imports (up to 16 names), verify types and reuse "
            "earlier hits. Prefer narrow imports. Use build_wait for edited modules at mathematical milestones. "
            "Avoid short yields and model polling. Read details for omitted errors. "
            "Return the project-relative files and a short guide to gaps. No approval transfers. "
            + instructions("primary_draft"))
    layout = ("First test the common representation, typeclass assumptions and one small use of each "
              "high-fanout operation. Keep a single owner for shared APIs. Compile those before expanding "
              "case splits. Reuse the verified names, argument order and simp lemmas. Before the registry, "
              "author-plan.json indexes existing Support files only. After the registry "
              "arrives, consult the matching author-plan.json for Support locations, consumers and "
              "stem/proof lanes. Keep heading slots even across unused sections. These are advisory "
              "source dependencies, not completion signals. Overlap independent proofs only on isolated "
              "copies with disjoint files and a pinned shared API. Recheck after any upstream edit. "
              "Fix repair_frontier files directly before retrying the root. blocked_files were not checked. "
              "For repeated errors test one representative case before generating siblings. "
              "Use targeted library imports from the first file, particularly in Support. "
              "A root import Mathlib loads the whole library again in each downstream compiler. "
              "When useful append one string of up to 16 space-separated names to lean_libraries.imports, "
              "inspect module_hint and verify your selection in Lean. Use broad imports if needed. "
              "With author_compiler and current imports, use mpv_probe.py --once for a slow file. "
              "Then build via incremental_lean_check. Inspect early consequences "
              "that invoke later proofs. Put genuinely shared prerequisite definitions and general lemmas "
              "in Support so earlier sections can import later ones when needed. Do not change the original "
              "route or put a paper-facing proof in another section to avoid a cycle. "
              "At module boundaries check section_import_risks and marker_placement in author-board.json. "
              "Resolve misplaced proofs and ambiguous line anchors before handing the project to local writers. "
              "Keep the actual statement and the proof in the assigned section modules. Additional files with "
              "similar names cannot stand in for those modules. Each use names "
              "the consumer, role and input. The two return paths distinguish source use from actual imports. ")
    layout += ("Use only binding-frontier.json entries matching the current board snapshot and inbox inventory. Read only the active module's batches file when its "
               "digest or the source inventory changes. The next list is only a preview. "
               "Address all IDs for one passage together, reusing a checked declaration where it really proves "
               "the exact goals. Do not reread the whole board or start separate agents per item. ")
    layout += instructions("primary_draft").lstrip() + " "
    if delegated:
        from .evidence_work import LEAD_GUIDE
        return (
            "You own the entire mathematical development of the frozen paper. Read the manuscript and start "
            "solving it now. Choose the order, representation, lemmas and tools. Write complete Lean "
            "definitions, statements, computations and proofs together across sections. Continue without "
            "waiting for a graph, inventory or review. Preserve hypotheses, directions, quantifiers and the "
            "written proof route. Identify gaps, repairs and alternate arguments precisely. A replacement proof "
            "does not verify the original argument. Use Support for common infrastructure and the assigned "
            "paper-order files for the source-facing arguments. When a statement precedes its written proof, "
            "define its proposition in the statement section and prove it in the proof section. " + layout +
            "Use incremental_lean_check as soon as a useful module is ready, then at mathematical milestones. "
            "Consult author-inbox.json and author-board.json at module boundaries. Read binding-frontier.json "
            "when ready. Add exact step, local goal and premise markers alongside the declarations you "
            "are already writing, only where unambiguous. Leave uncertain choices to the evidence team. "
            "Prioritize the foundations "
            "listed under inventory.high_impact when useful. These counts are advisory. Check the distinct "
            "statement, proof and context edges against the original, and flag missing or incorrect dependencies. "
            "Keep going if the board is empty.\n" + LEAD_GUIDE +
            "\nFor clear correspondences prefer one -- mpv:node @label:thm:main comment immediately above "
            "a declaration (use the actual TeX label), or -- mpv:node @lines:paper.tex:31-35 for its exact "
            "statement lines. Use -- mpv:proof NODE_ID for a separate proof and -- mpv:witness NODE_ID "
            "for the constructed object. Keep the actual mathematical claims as proposition-valued declarations. "
            "If the original proofs and computations are done, return the project-relative Lean files and a "
            "short guide immediately. Subsequent local work, audits and full acceptance are mandatory.")
    return (
        "You own the entire mathematical development of the frozen paper. Read the manuscript and start "
        "solving it now. Choose the order, definitions, lemmas and tools. Write and compile definitions, "
        "statements and full proofs together. Continue across sections without waiting for an inventory, "
        "a graph, a reviewer or an approval. Reuse pinned libraries. Build at useful milestones via "
        "incremental_lean_check. Put reusable lemmas in Support and the source-facing arguments in the "
        "indicated paper-order files. Preserve the argument, hypotheses, quantifiers and directions. " + layout +
        "Identify gaps, repairs and alternate proofs explicitly. Never claim that an alternate proof "
        "establishes the original argument. The controller handles reporting and independent review.\n"
        "At module boundaries read author-inbox.json for new feedback and author-board.json for IDs, "
        "assigned files and missing evidence. binding-frontier.json highlights missing source bindings in "
        "already started modules. Consider inventory.high_impact for foundations. "
        "They update while you work. Use the separate statement, "
        "proof and context dependencies to cross-check the manuscript. Flag missing or incorrect edges, "
        "never rewrite the manuscript graph to fit Lean. Consult the original passages. "
        "Resolve applicable concerns and local obligations in Lean. Continue solving if the board is empty. "
        + guide() + "\nFor exceptional mappings use working_evidence to obtain a version-bound "
        "working_template and submit working-statements.json. Avoid repeated checklists. Finish the "
        "entire mathematics in this turn when possible. Submit just the draft payload with project-relative "
        "Lean files and a short guide to remaining gaps. All checks and reviews still run.")


def _board_rows(inventory, view):
    """Surface only missing local bindings in detail, alongside the source dependency roles."""
    layout = paper_layout(inventory)
    pending = {n["id"]: [] for n in inventory["nodes"]}
    by_node = {n["id"]: [] for n in inventory["nodes"]}
    index = view["index"]
    steps = {(row["node"], row["step"]) for row in index["steps"]}

    def need(nid, role, item):
        loc = item["source"]
        pending[nid].append({"role": role, "id": item["id"], "step": item.get("step"), "claim": item["claim"],
                             "file": loc["file"], "lines": [loc["start_line"], loc["end_line"]]})

    for key, goal in mandatory_goals(inventory).items():
        by_node[goal["node"]].append(key)
        entry = index["goals"].get(key)
        if not isinstance(entry, dict) or not (entry.get("proved") or entry.get("proof")):
            need(goal["node"], "goal" if not entry else "certificate", goal)
    rows = []
    for node in layout_rows(inventory):
        nid = node["id"]
        if node["scope_role"] == "target":
            for step in node["proof_steps"]:
                if (nid, step["id"]) not in steps:
                    need(nid, "step", step)
        rows.append({"id": nid, "kind": node["kind"], "number": node["printed_number"],
                     "source": node["source"], "file": layout[node["section"]],
                     "proof_file": layout[node["proof_section"] or node["section"]],
                     "goals": by_node[nid], "steps": [s["id"] for s in node["proof_steps"]],
                     "unbound": pending[nid],
                     "dependencies": {role: node[role + "_dependencies"]
                                      for role in ("statement", "proof", "context")}})
    return rows


class LiveBoard:
    """The editable inbox and board are never inputs to acceptance."""

    def __init__(self, context):
        self.context = context
        self.store = Store(context.run)
        self.intake = context.inputs["intake"]["manifest"]["sha256"]
        self.last = self.error = None

    def withdraw(self, state, *, support=None, reason=None):
        """Remove active pointers before announcing the unavailable projection."""
        work = self.context.work
        base = {"state": state, "advisory_only": True}
        write_json(work / "binding-frontier.json", {**base, "batches": {}, "files": {}})
        write_json(work / "author-plan.json", {**base, **(support or {})})
        write_json(work / "author-board.json", {**base, "nodes": [], "reason": reason})

    def refresh(self):
        from . import author_capture, author_inbox
        ctx = self.context
        project = inside(ctx.work, "project", exists=False)
        snapshot = author_inbox.snapshot(ctx.run, self.intake, store=self.store, project=project)
        author_inbox.publish_snapshot(ctx.work, snapshot)
        source = snapshot.get("inventory")
        path = ctx.work / "author-board.json"
        if not source or not project.is_dir():
            from .author_plan import shared_index
            manifest = tree_manifest(project) if project.is_dir() else {}
            shared = {file: item for file, item in manifest.items()
                      if file == "PaperOrder/Support.lean" or file.startswith("PaperOrder/Support/")}
            key = ("awaiting_registry", digest(shared))
            if self.last != key:
                self.withdraw("awaiting_registry", support={
                    "support": shared_index(project, shared), "support_sha256": key[1]})
                self.last = key
            return
        manifest = tree_manifest(project)
        signature = (source["attempt"], source["manifest_sha256"], source.get("machine_check"), digest(manifest))
        if self.last == signature:
            return
        saved = self.store.committed_attempt(source["attempt"])
        require(saved and saved["manifest"]["sha256"] == source["manifest_sha256"],
                "Working source was superseded.")
        inventory = saved["result"]["data"]
        view = author_capture.capture(ctx.work, inventory)
        require(view["project_sha256"] == signature[-1], "Working Lean changed during collection.")
        nodes = _board_rows(inventory, view)
        from .author_plan import projection
        plan = projection(project, manifest, source, nodes)
        if ctx.config.get("core_proof_workers"):
            from .core_contract import live_imports, proposals
            assigned = {nid for nid,binding in view["index"]["nodes"].items()
                        if isinstance(binding,dict) and (binding.get("proof") or binding.get("proved"))}
            plan["core_proofs"] = proposals(inventory,closures=live_imports(project,manifest),assigned=assigned)
        from .working_layout import marker_placement, section_routes
        placement = None
        try:
            risks = section_routes(inventory,paper_layout(inventory),project)
            placement = marker_placement(ctx.work,inventory,paper_layout(inventory),view)
        except (OSError,KeyError,ValueError) as error:
            risks = [{"navigation_unavailable": str(error)[:160]}]
        counts = {k: len(view["index"].get(k, [])) for k in ("nodes", "goals", "steps", "premises")}
        # Expose the next concrete binding at the writer's current module.
        # No inferred correspondence is written back into the inventory.
        from .binding_frontier import binding_frontier, publish_batches
        frontier = binding_frontier(nodes, view["index"], inventory)
        require(tree_manifest(project) == manifest, "Working Lean changed during planning.")
        if "machine_check" in source:
            current = {r["id"]: r["attempt"] for r in self.store.jobs(
                only={"inventory", "inventory_checks"}, with_results=False, manifest_summary=True)
                       if r["state"] == "done"}
            require(current == {"inventory": source["attempt"], "inventory_checks": source["machine_check"]["attempt"]},
                    "Working registry changed during planning.")
        snapshot_key = {"inventory_attempt": signature[0], "machine_check": signature[2],
                        "project_sha256": signature[-1]}
        write_json(ctx.work / "author-plan.json", {**plan, **snapshot_key})
        publish_batches(ctx.work, {**frontier, **snapshot_key, "state": "candidate"})
        write_json(path, {"state": "candidate", "advisory_only": True, "inventory": source,
                          **snapshot_key, "captured": counts, "next_bindings": "binding-frontier.json", "section_import_risks":risks,
                          "marker_placement": placement, "schedule": "author-plan.json",
                          "nodes": nodes, "unresolved": view["unresolved"], "suggested": view["suggested"]})
        self.last = signature
        ctx.emit("continuous_author_capture", {"inventory": source["attempt"], "project_sha256": signature[-1],
                 "captured": counts, "unresolved": len(view["unresolved"])})

    def poll(self):
        try:
            self.refresh()
            self.error = None
        except (ContractError, OSError, ValueError, TypeError, KeyError) as error:
            # Sources can be between writes. Withdraw the previous projection.
            detail = str(error)[:350]
            if detail != self.error:
                self.context.emit("author_capture_deferred", {"reason": detail})
                self.error = detail
                self.withdraw("retrying", reason=detail)
            self.last = None


@contextmanager
def collect_during_turn(context, enabled):
    if not enabled:
        yield
        return
    board = LiveBoard(context)
    stop = Event()

    def monitor():
        while not stop.wait(2.0):
            board.poll()

    board.poll()
    with background_monitor("mpv-author-evidence", monitor, stop, inherit=False,
                            finish=lambda: None if context.cancelled() else board.poll()):
        yield


def project_index(work, inventory, targets, *, explicit=None):
    """Re-extract evidence from the immutable source, independent of editable hints."""
    from . import author_capture, author_index
    owned = {row["node"] for row in explicit["mappings"]} if explicit else set()
    require(owned <= set(targets), "Explicit bindings outside the assigned scope.")
    remaining = sorted(set(targets) - owned)
    view = author_capture.capture(work, inventory, targets=remaining)
    value, receipt = author_index.expand(view["index"], work, inventory, remaining)
    if owned:
        # A node and all its subordinate obligations have one source of bindings.
        own_goals = mandatory_goals(inventory, owned)
        for field in ("mappings", "proof_steps", "repairs"):
            value[field].extend(explicit[field])
        for field in ("local_goals", "local_checks", "local_contexts"):
            value[field].extend(row for row in explicit[field] if row["id"] in own_goals)
        value["modules"] = list(dict.fromkeys([*explicit["modules"], *value["modules"]]))
        receipt.update(explicit_nodes=sorted(owned), candidate_sha256=digest(value))
    require(view["project_sha256"] == digest(tree_manifest(work / "project")),
            "Source changed while binding its Lean declarations.")
    receipt.update(project_sha256=view["project_sha256"], inventory_sha256=digest(inventory),
                   unresolved=view["unresolved"])
    return value, receipt


def full_interfaces(task, context, candidate):
    """Check the statement handoff. Proof evidence may still need an author turn."""
    inventory = data(context.inputs, "inventory")
    targets = set(task.options["target_nodes"])
    nodes = {n["id"]: n for n in inventory["nodes"] if n["id"] in targets}
    layout = data(context.inputs, "node_plan")["module_layout"]
    if (set(nodes) != targets or {row["node"] for row in candidate["mappings"]} != targets
            or any(layout[nodes[row["node"]]["section"]] != row["file"]
                   or nodes[row["node"]]["kind"] == "construction" and not row["construction"]
                   for row in candidate["mappings"])):
        return False
    from .preflight import conflicting_witnesses
    if conflicting_witnesses(candidate["mappings"]):
        return False
    goals = mandatory_goals(inventory, targets)
    if any({row["id"] for row in candidate[field]} != goals.keys() for field in ("local_goals", "local_contexts")):
        return False
    validate(candidate, SCHEMAS["statements"])
    validate_project_candidate(candidate, task, context)
    return True


def adopt_source(task, context):
    """Promote code to a candidate, never to a check, review or verdict."""
    if (not active(context.config) or task.role != "statements" or not task.options.get("paper_batch")
            or context.config.get("rework")):
        return None
    if (later := context.inputs.get("working_draft")) and later["result"]["data"].get("available"):
        # A fresh working submission supersedes earlier text. Its explicit
        # selections are handled by adopt_primary_candidate or the writer.
        return None
    draft = context.inputs.get("primary_draft")
    if not draft:
        return None
    result = draft["result"]
    info = result["data"]
    if ((info.get("local_evidence") or {}).get("requires_author_confirmation")
            or not info.get("continuous") or not info.get("native_response_complete") or not info.get("available")
            or not info.get("source_only") or info.get("acceptance_inherited") is not False
            or info["intake_sha256"] != context.inputs["intake"]["manifest"]["sha256"]
            or result.get("origin") or not result.get("session_id")):
        return None
    root = Path(draft["artifact"])
    inventory = data(context.inputs, "inventory")
    explicit = None
    rebase = False
    if info.get("explicit_mapping"):
        mapping = info.get("working_statements") or {}
        if not mapping.get("candidate"):
            return None
        rebase = mapping.get("inventory") != digest(inventory)
        if rebase:
            from .author_scope import author_holds
            if (result.get("synthetic") or author_holds(result) != set() or info.get("formal_author_required")
                    or info.get("draft_recovered") or info.get("draft_continuation")
                    or not mapping.get("complete")
                    or task.options.get("early_statement_section") or not mapping.get("source_attempt")
                    or set(task.options["target_nodes"]) != {node["id"] for node in inventory["nodes"]}):
                return None
        explicit = read_json_at(root, mapping["candidate"])
        validate(explicit, SCHEMAS["statements"])
        if explicit["repairs"] or explicit["project"] != "project":
            return None
    with TemporaryDirectory(dir=context.work, prefix=".promote-") as temp:
        work = Path(temp)
        manifest = freeze_tree(inside(root, "project"), work / "project")
        expected = {name[8:]: binding for name, binding in draft["manifest"]["files"].items()
                    if name.startswith("project/")}
        require(manifest["files"] == expected and manifest["sha256"] == info["project_sha256"],
                "Continuous source differs from the committed author project.")
        try:
            if rebase:
                # Never fill a reopened statement from a marker in the old source.
                # Require a full set of explicitly selected, current interfaces.
                from .working_statements import seed_working_mappings
                from .author_index import catalogue
                value = {key: [] for key in ("mappings", "modules", "local_goals", "local_checks",
                                             "local_contexts", "proof_steps", "repairs")}
                value["project"] = "project"
                report = seed_working_mappings(task, replace(context, work=work), draft, value)
                if not report or report["remaining"] or report["missing_local_goals"] or report["statement_layout_repairs"]:
                    return None
                names = catalogue(work / "project")
                selected = [m[k] for m in value["mappings"] for k in ("statement","construction") if m.get(k)]
                selected += [g["goal"] for g in value["local_goals"]]
                if any(len(names.get(name, [])) != 1 for name in selected):
                    return None
                receipt = {"inventory_sha256": digest(inventory), "candidate_sha256": digest(value),
                           "project_sha256": manifest["sha256"], "rebased_from": mapping["inventory"],
                           "target_names_only": report["target_names_only"], "unresolved": [],
                           "proof_evidence_reopened": report["proof_evidence_reopened"],
                           "acceptance_inherited": False}
            else:
                value, receipt = project_index(work, inventory, task.options["target_nodes"], explicit=explicit)
            write_json(context.work / "author-capture.json", receipt)
            if not full_interfaces(task, replace(context, work=work), value):
                context.emit("author_capture_incomplete", {"source": draft["attempt"],
                             "unresolved": len(receipt["unresolved"])})
                return None
        except (ContractError, ValueError) as error:
            context.emit("author_capture_incomplete", {"source": draft["attempt"], "reason": str(error)[:350]})
            return None
        (work / "project").rename(context.work / "project")
    session = result["session_id"]
    context.emit("continuous_source_adopted", {"source": draft["attempt"], "nodes": len(value["mappings"]),
                 "goals": len(value["local_goals"]), "steps": len(value["proof_steps"])})
    return Result(value, synthetic=bool(result.get("synthetic")), origin={
        "kind": "inherited", "role": "statements", "same_run_working_candidate": True,
        "session_id": session, "producer_sessions": [session, *result.get("additional_sessions", [])],
        "attempt": draft["attempt"],
        "artifact_sha256": draft["manifest"]["sha256"], "automatic_capture": True})


def seed_missing(task, context, template):
    """Retain precise declarations even if one missing item needs an author choice."""
    if (not active(context.config) or not task.options.get("paper_batch")
            or context.config.get("rework") or not context.inputs.get("primary_draft")):
        return False
    inventory = data(context.inputs, "inventory")
    try:
        value, receipt = project_index(context.work, inventory, task.options["target_nodes"], explicit=template)
        if len(value["mappings"]) <= len(template["mappings"]):
            return False
        from .preflight import populate_statement_contexts, statement_context_template
        defaults = statement_context_template(inventory, task.options["target_nodes"])
        value["local_contexts"] = populate_statement_contexts(defaults, value["local_contexts"])
        receipt.update(candidate_sha256=digest(value), contexts=len(value["local_contexts"]))
        template.update(value)
        write_json(context.work / "captured-bindings.json", receipt)
        context.emit("continuous_source_seeded", {"nodes": len(value["mappings"]),
                     "goals": len(value["local_goals"]), "unresolved": len(receipt["unresolved"])})
        return True
    except (ContractError, ValueError) as error:
        context.emit("continuous_seed_deferred", {"reason": str(error)[:350]})
        return False
