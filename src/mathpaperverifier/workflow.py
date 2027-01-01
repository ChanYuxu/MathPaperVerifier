"""The program-owned loop. Mathematical content is supplied by role components."""
from .core.contracts import Task, digest
from .core.obligations import proof_targets


FINAL_REVIEW_INPUTS = ("report_draft", "intake", "inventory", "statements", "interface_checks", "backtranslation",
                       "statement_review", "proofs", "proof_checks", "proof_review", "citations",
                       "citation_checks", "literature", "historical_checks", "change_impact", "revision_review", "edition_review")
FINAL_REVIEW_PARTS = {
    "literature": ("intake", "inventory", "literature", "historical_checks"),
    "citation_sources": ("intake", "inventory", "citations", "proof_checks"),
    "citation_application": ("intake", "inventory", "citations", "proof_checks", "citation_checks"),
    "report": FINAL_REVIEW_INPUTS,
}


def final_part_id(part):
    return "final_review/" + part


def terminal_parts(split_correspondence=False):
    if split_correspondence:
        correspondence = ("intake", "inventory", "statements", "interface_checks", "backtranslation", "statement_review",
                          "proofs", "proof_checks", "proof_review", "citations", "citation_checks")
        return {**FINAL_REVIEW_PARTS, "correspondence": correspondence}
    return FINAL_REVIEW_PARTS


def paper_tasks(agent: str = "codex.exec", *, scheduled_reviews=False, split_correspondence=False, continuous=False,
                overlap_completion=False, literature_drafter=None,
                support_author=None, primary_author=None, interface_author=None, documentary_author=None, early_statement_reviewer=None) -> list[Task]:
    def worker(name, stage, dependencies):
        return Task(name, agent, stage, tuple(dependencies), role=name)
    if scheduled_reviews:
        parts = terminal_parts(split_correspondence)
        terminal = [Task(final_part_id(part), agent, 5, dependencies, role="final_review",
                         options={"final_part": part, "split_correspondence": split_correspondence})
                    for part, dependencies in parts.items()]
        terminal.append(Task("final_review", "review.final.aggregate", 5, FINAL_REVIEW_INPUTS + tuple(map(final_part_id, parts)),
                             options={"split_correspondence": split_correspondence}))
    else:
        terminal = [worker("final_review", 5, FINAL_REVIEW_INPUTS)]
    return [
        Task("intake", "source.frozen", 1),
        worker("edition_review", 1, ["intake"]),
        worker("inventory", 2, ["intake"]),
        worker("independent_inventory", 2, ["intake"]),
        *([Task("support_draft", "lean.support-draft", 2, ("intake",), options={"agent": support_author})] if support_author else []),
        *([Task("primary_draft", "lean.support-draft", 2, ("intake",), options={"agent": primary_author})] if primary_author else []),
        *([Task("working_draft", "lean.support-draft", 3, ("intake", "primary_draft"),
                options={"agent": primary_author, "snapshot_inventory": True,
                         **({"resume_unfinished": True} if continuous else {})})]
          if early_statement_reviewer and primary_author and (not continuous or overlap_completion) else []),
        *([Task("early_statement_review", "review.working-module", 3, ("intake",),
                options={"agent": early_statement_reviewer, **({"continuous": True} if continuous else {})})] if early_statement_reviewer else []),
        *([Task("interface_draft", "lean.support-draft", 3, ("intake",), options={"agent": interface_author})]
          if interface_author else []),
        Task("inventory_checks", "inventory.validate", 2, ("intake", "inventory")),
        worker("graph_review", 2, ["intake", "inventory", "inventory_checks", "independent_inventory"]),
        Task("source_change_plan", "revision.source", 2, ("intake", "inventory", "graph_review")),
        Task("node_plan", "nodes.plan", 2, ("intake", "inventory", "graph_review", "source_change_plan")),
        Task("statements", "nodes.aggregate", 3, ("intake", "inventory", "node_plan"), options={"aggregate": "statements"}),
        # A statement rework can carry a previously reviewed repair. Bind
        # the original source again before checking both Lean certificates.
        Task("interface_checks", "lean.audit", 3, ("intake", "inventory", "statements"), options={"project_job": "statements", "replay": False, "workspace_scope": "paper:integration"}),
        Task("backtranslation", "nodes.aggregate", 3, ("inventory", "node_plan", "interface_checks"), options={"aggregate": "backtranslation"}),
        Task("statement_review", "nodes.aggregate", 3, ("inventory", "node_plan", "interface_checks", "backtranslation"), options={"aggregate": "statement_review"}),
        Task("proofs", "nodes.aggregate", 4, ("intake", "inventory", "node_plan", "statements", "interface_checks", "statement_review"), options={"aggregate": "proofs"}),
        Task("proof_checks", "lean.audit", 4, ("intake", "inventory", "interface_checks", "proofs"), options={"project_job": "proofs", "replay": False, "workspace_scope": "paper:integration"}),
        Task("proof_review", "nodes.aggregate", 4, ("intake", "inventory", "node_plan", "proofs", "proof_checks"), options={"aggregate": "proof_review"}),
        *([Task("citation_sources", "citations.sources", 4, ("intake",),
                 options={"agent": documentary_author, "snapshot_inventory": True})] if documentary_author else []),
        worker("citations", 4, ["intake", "inventory", "proofs", "proof_checks"] + (["citation_sources"] if documentary_author else [])),
        *([Task("archive_precheck", "lean.audit", 5, ("intake", "inventory", "interface_checks", "proofs", "proof_checks"),
                 options={"project_job": "proofs", "replay": True, "check_delivery_archive": True, "archive_precheck": True})]
          if documentary_author else []),
        Task("citation_checks", "lean.audit", 5, ("intake", "inventory", "interface_checks", "proofs", "proof_checks", "citations")
             + (("archive_precheck",) if documentary_author else ()),
             options={"project_job": "citations", "replay": True, "check_delivery_archive": True}),
        *([Task("literature_draft", "history.dossier", 4, ("intake", "citation_sources"),
                options={"agent": literature_drafter, "snapshot_inventory": True})] if literature_drafter else []),
        worker("literature", 4, ["intake", "inventory", "graph_review"] +
               (["literature_draft"] if literature_drafter else [])),
        Task("historical_checks", "history.isolated", 5, ("intake", "inventory", "literature")),
        Task("change_impact", "revision.implementation", 5, ("intake", "inventory", "source_change_plan", "interface_checks", "proof_checks", "citation_checks", "citations", "literature")),
        worker("revision_review", 5, ["intake", "inventory", "change_impact", "interface_checks", "proof_checks", "citation_checks", "citations", "literature"]),
        Task("report_draft", "report.draft", 5, ("inventory", "change_impact", "revision_review", "citation_checks", "historical_checks", "proof_review", "statement_review", "edition_review")),
        *terminal,
        Task("acceptance", "policy.accept", 6, ("report_draft", "intake", "inventory", "inventory_checks", "graph_review",
             "independent_inventory", "statements", "interface_checks", "backtranslation", "statement_review",
             "proofs", "proof_checks", "proof_review", "citations", "citation_checks", "literature", "historical_checks", "final_review", "edition_review", "change_impact", "revision_review")),
        Task("delivery", "report.offline", 7, ("report_draft", "acceptance", "intake", "inventory", "proofs", "citations",
             "interface_checks", "statement_review", "proof_review", "citation_checks", "historical_checks", "final_review", "change_impact", "revision_review", "edition_review")),
    ]


REWORK = {"graph_review": "inventory", "statement_review": "statements", "proof_review": "proofs",
          "final_review": {"inventory": "inventory", "statement": "statements", "proof": "proofs",
                           "citation": "citations", "literature": "literature"}}


def early_statement_tasks(clearance, references, config):
    """Run the ordinary Step 3 components on a separately bound source slice."""
    section = clearance["section"]
    prefix = "early-statement/" + digest([section, clearance["fingerprint"]])[:24] + "/"
    options = {"early_statement_section": section, "target_nodes": clearance["targets"],
               "pinned_inputs": {name: references[name] for name in ("intake", "inventory", "inventory_checks")}}
    if clearance.get("candidate_only"):
        options["candidate_only"] = True

    def task(name, component, dependencies=(), *, role=None, aliases=None, **settings):
        targets = {key: prefix + value for key, value in (aliases or {}).items()}
        return _bound(config, prefix + name, component, 3, (prefix + k for k in dependencies), role,
                      {**options, **settings, "input_aliases": targets})

    plan = task("plan", "nodes.plan", clearance=clearance, graph_wave=references["graph_review"])
    author = task("author", "agent", ("plan",), role="statements",
                  aliases={"node_plan": "plan", "early_clearance": "plan"}, node=clearance["targets"][0],
                  planned_files=clearance["planned_files"], batch=True, batch_sections=list(clearance["planned_files"]))
    check = task("check", "lean.audit", ("plan", "author"),
                 aliases={"node_plan": "plan", "early_clearance": "plan"}, project_job=author.id,
                 replay=False, layout_phase="statement", workspace_scope="early-statement:" + section)
    if clearance.get("candidate_only"):
        # A single external mapping pass can seed the ordinary writer. No
        # translation, reader or approval is spawned on a provisional graph.
        return [plan, author, check]
    reading = {"interface_checks": "check", "early_clearance": "plan"}
    back = task("translate", "agent", ("plan", "check"), role="backtranslation", aliases=reading, review_partition=True)
    direct = task("direct", "agent", ("plan", "check"), role="statement_review", aliases=reading,
                  review_partition=True, statement_review_part="direct")
    compare = task("compare", "agent", ("plan", "check", "translate"), role="statement_review",
                   aliases={**reading, "backtranslation": "translate"}, review_partition=True, statement_review_part="round_trip")
    return [plan, author, check, back, direct, compare]


def early_proof_tasks(clearance, references, config, owners):
    """A passive author checkpoint, full Step 4 audit and a separate route reader."""
    prefix = "early-statement/" + digest(["proof", clearance["fingerprint"], owners])[:24] + "/"
    options = {"early_proof": True, "early_statement_section": clearance["section"],
               "early_proof_section": clearance["proof_section"], "target_nodes": clearance["targets"],
               "planned_files": clearance["planned_files"], "statement_owners": owners,
               "pinned_inputs": {key: references[key] for key in ("intake", "inventory", "inventory_checks")}}

    def task(name, component, dependencies=(), *, role=None, aliases=None, **settings):
        return _bound(config, prefix + name, component, 4, dependencies, role,
                      {**options, **settings, "input_aliases": aliases or {}})

    plan = task("plan", "nodes.plan", clearance=clearance, graph_wave=references["graph_review"])
    branches = sorted(set(owners.values()))
    checks = [branch + "check" for branch in branches]
    reviews = [branch + key for branch in branches for key in ("direct", "compare")]
    anchor = owners[clearance["targets"][0]] + "check"
    aliases = {"node_plan": plan.id, "early_clearance": plan.id, "interface_checks": anchor}
    capture = task("capture", "agent", (plan.id, anchor, *reviews), role="proofs",
                   local_statement_reviews=reviews, aliases=aliases)
    audit = task("proof-check", "lean.audit", (plan.id, capture.id, *checks), aliases=aliases,
                 project_job=capture.id, replay=False, layout_phase="proof",
                 workspace_scope="early-proof:" + clearance["proof_section"])
    reader = task("proof-review", "agent", (plan.id, capture.id, audit.id), role="proof_review",
                  aliases={"proofs": capture.id, "proof_checks": audit.id, "early_clearance": plan.id},
                  review_partition=True)
    return [plan, capture, audit, reader]


def _bound(config, job, component, stage, dependencies, role, options):
    """All stages resolve implementations here. The required capability stays fixed."""
    impl = (config["role_bindings"].get(role, config["agent_component"]) if role
            else config["component_bindings"].get(component, component))
    return Task(job, impl, stage, tuple(dict.fromkeys(dependencies)), role=role,
                options={**options, "capability": "agent" if role else component})


def expand_nodes(plan, config):
    if config.get("execution_granularity") in {"section", "paper"}:
        return expand_sections(plan, config)
    return _expand(plan, config, "node")


def expand_sections(plan, config, *, proof_groups=None, shared_proof_base=False):
    mode = "paper" if config.get("execution_granularity") == "paper" else "section"
    return _expand(plan, config, mode, proof_groups, shared_proof_base)


def _node_batches(plan, phase):
    """One item per job. Proof merge indices retain positions of skipped definitions."""
    targets = proof_targets(plan["nodes"]) if phase == "proof" else None
    for index, node in enumerate(plan["nodes"]):
        nid = node["id"]
        if targets is None:
            deps = node["statement_dependencies"] + node["context_dependencies"]
        elif nid in targets:
            deps = [dep for dep in node["proof_dependencies"] if dep in targets]
        else:
            continue
        yield {"id": nid, "nodes": [nid], "dependencies": deps, "index": index, "source": node}


def add_integration_evidence(gates, groups, base_tasks):
    for check, phase in (("interface_checks", "statements"), ("proof_checks", "proofs")):
        if groups[phase]:
            gates[check] = [*base_tasks[check].dependencies, groups[phase][-1]]


def _expand(plan, config, mode, proof_groups=None, shared_proof_base=False):
    """One author → compiler → independent readers → merge chain for all three scopes."""
    from .core.batches import paper_batches, review_batches, section_batches
    from .core.rolling import proof_windows

    tasks, groups = [], {key: [] for key in ("statements", "backtranslation", "statement_review", "proofs", "proof_review")}
    prefix = "node/" + config.get("_node_namespace", plan["binding"][:16]) + "/"
    grouped = mode != "node"
    rolling = mode == "paper" and config.get("execution_profile") == "prompt-paced"
    batches_for = {"node": _node_batches, "section": section_batches, "paper": paper_batches}[mode]
    impacts = plan.get("material_impacts", [])
    source = ["intake", "inventory"]
    common = source + ["node_plan"]
    local_reviews, written = {}, []
    statement_worker = statement_check = None

    def emit(name, scope, deps, *, component="agent", role=None, **options):
        layout = plan["module_layout"]
        job = prefix + name + ":" + scope["id"]
        fields = {"node": scope["id"], "target_nodes": scope["nodes"]}
        if grouped:
            sections = scope["sections"]
            fields.update(batch=True, batch_key=scope["key"], batch_sections=sections,
                          paper_batch=scope.get("paper", False), review_partition=scope.get("review_partition", False),
                          planned_file=layout[sections[0]], planned_files={s: layout[s] for s in sections})
        elif role:
            node = scope["source"]
            section = node["proof_section"] if role == "proofs" else None
            fields["planned_file"] = layout[section or node["section"]]
        if role or grouped:
            fields["material_guards"] = [r for r in impacts if r["node"] in scope["nodes"] and r["dimension"] == phase]
        tasks.append(_bound(config, job, component, stage, deps, role, {**fields, **options}))
        return job

    def written_review(scope):
        agent = config["role_bindings"].get("written_proof_review", config["agent_component"])
        return emit("written_review", scope, source + ["graph_review"], component="review.written-proofs", agent=agent)

    def readers(scope, worker, check, split):
        if phase == "proof":
            deps, options = source + [worker, check], {}
            if grouped and config.get("written_proof_audit_seconds"):
                original = scope.get("written_source") or written_review(scope)
                deps.extend(["graph_review", original])
                options["written_proof_job"] = original
            return [emit("proof_review", scope, deps, role="proof_review",
                         input_aliases={"proofs": worker, "proof_checks": check}, **options)]
        interface = {"interface_checks": check}
        blind = emit("backtranslation", scope, [check], role="backtranslation", input_aliases=interface)
        groups["backtranslation"].append(blind)
        jobs, part = [], {}
        if split:
            direct = {**scope, "id": scope["id"] + "/direct", "review_partition": True}
            jobs.append(emit("statement_review", direct, source + [check], role="statement_review",
                             input_aliases=interface.copy(), statement_review_part="direct"))
            scope = {**scope, "id": scope["id"] + "/round-trip", "review_partition": True}
            part["statement_review_part"] = "round_trip"
        jobs.append(emit("statement_review", scope, source + [check, blind], role="statement_review",
                         input_aliases={**interface, "backtranslation": blind}, **part))
        return jobs

    for phase, stage, role in (("statement", 3, "statements"), ("proof", 4, "proofs")):
        proof = stage == 4
        batches = list(batches_for(plan, phase))
        split = grouped and not proof and config.get("parallel_statement_review", False)
        slots = config.get("workers", 1)
        width = min(config.get("review_parallelism", 1), slots // 2 if split else slots)
        if rolling and proof:
            if config.get("written_proof_audit_seconds") and batches:
                capacity = min(config["workers"], config.get("process_workers", config["workers"]))
                count = min(config["review_parallelism"], max(1, capacity - 2))
                written = [(written_review(s), set(s["nodes"])) for s in review_batches(batches[0], plan["nodes"], count, phase)]
            batches = proof_windows(plan, batches, local_reviews, groups=proof_groups)
        order = {nid: i for i, nid in enumerate([b["id"] for b in batches] if grouped else plan["order"])}
        previous = previous_author = None
        for index, batch in enumerate(batches):
            parents = batch["dependencies"]
            merge_prefix = prefix + phase + "_merge:"
            upstream = [merge_prefix + dep for dep in parents]
            base = merge_prefix + max(parents, key=order.__getitem__) if parents else ("statements" if proof else None)
            aliases, local = {}, {}
            if not proof:
                deps = common + upstream + ["graph_review"] if grouped else source + ["graph_review", "node_plan"] + upstream
                if rolling and config.get("author_mode") == "continuous":
                    deps.append("primary_draft")
            elif rolling:
                predecessor = previous_author or statement_worker
                base = statement_worker if shared_proof_base else predecessor
                deps = common + upstream + [base, statement_worker, statement_check, *batch["required_reviews"]]
                aliases = {"statements": statement_worker, "interface_checks": statement_check}
                local = {"local_statement_reviews": batch["required_reviews"], "rolling_author": True}
                if shared_proof_base:
                    local.update(shared_proof_base=True, queue_after=predecessor)
            else:
                required = ["statements", "interface_checks", "statement_review"]
                deps = common + (upstream + required if grouped else required + upstream)
            worker = emit(phase, batch, deps, role=role, base_job=base, input_aliases=aliases, **local)
            interface = statement_check if rolling else "interface_checks"
            audit = {"anticipate_integration": True} if proof else {}
            if grouped:
                audit.update(workspace_scope="paper:batch" if batch.get("paper") else phase + ":" + batch["key"],
                             input_aliases={"interface_checks": interface} if rolling and proof else {},
                             anticipate_integration=proof)
            inputs = [worker, interface] if proof and grouped else [interface, worker] if proof else [worker]
            check = emit(phase + "_check", batch, common + inputs, component="lean.audit",
                         project_job=worker, replay=False, layout_phase=phase, **audit)
            if rolling and not proof:
                statement_worker, statement_check = worker, check
            if proof and written:
                scopes = [{**batch, "id": batch["id"] + "/review-" + str(i), "review_partition": True,
                           "nodes": subset, "written_source": key}
                          for i, (key, members) in enumerate(written, 1)
                          if (subset := [nid for nid in batch["nodes"] if nid in members])]
            else:
                scopes = review_batches(batch, plan["nodes"], width, phase) if grouped else [batch]
            reviews = []
            for scope in scopes:
                jobs = readers(scope, worker, check, split)
                reviews.extend(jobs)
                if rolling and not proof:
                    local_reviews.update({nid: jobs for nid in scope["nodes"]})
            groups[phase + "_review"].extend(reviews)
            evidence = [worker, check, *reviews]
            if proof:
                frozen = ["statements", "interface_checks"]
                evidence = evidence + frozen if grouped else frozen + evidence
            options = {"review_jobs": reviews, "split_statement_review": split} if grouped else {}
            previous = emit(phase + "_merge", batch, common + evidence + ([previous] if previous else []),
                            component="nodes.merge", candidate_job=worker, check_job=check, review_job=reviews[0],
                            previous_merge=previous or ("statements" if proof else None), base_job=base, phase=phase,
                            merge_index=batch.get("index", index), retry_target=worker, **options)
            groups[role].append(previous)
            previous_author = worker
    bases = {task.id: task for task in paper_tasks(config["agent_component"])}
    gates = {name: list(bases[name].dependencies) + ids for name, ids in groups.items()}
    add_integration_evidence(gates, groups, bases)
    if (rolling and config.get("early_citation_sources") and groups["proofs"]
            and config.get("_archive_precheck", all(config["component_bindings"].get(k, k) == k
                      for k in ("lean.audit", "nodes.merge", "nodes.aggregate")))):
        # Rehearse the exact final three-way merge. This is NOT a merge receipt.
        opts = next(t.options for t in tasks if t.id == groups["proofs"][-1])
        gates["archive_precheck"] = list(dict.fromkeys([
            "intake", "inventory", "interface_checks", opts["previous_merge"],
            opts["candidate_job"], opts["check_job"], opts["base_job"]]))
    return tasks, gates
