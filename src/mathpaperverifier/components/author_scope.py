"""Limit early compilation to the explicitly released part of a partial draft."""
from ..core.contracts import Task, digest, require


def listed_nodes(plan, candidate):
    """A release identifies draft bindings the writer is ready to submit for checks."""
    scope = candidate.get("ready_for_checks")
    if scope is None:
        return []
    aliases = scope["nodes"]
    names = {n["key"]:n["id"] for n in plan["nodes"]}
    require(aliases and len(aliases) == len(set(aliases)) and set(aliases) < names.keys()
            and scope["reason"].strip(), "A partial release needs distinct, assigned node aliases, "
            "a reason and at least one outstanding node.")
    released = {names[k] for k in aliases}
    require(released <= candidate["index"]["nodes"].keys(),
            "A released node has no source declaration.")
    # An exact local identifier is necessary for each required target. The
    # separate compiler and independent readers check the actual declarations.
    missing = [g["key"] for g in plan["goals"] if g["owner"] in aliases and
               g["id"] not in candidate["index"].get("goals",{})]
    require(not missing, "Missing local targets for early checks: " + ", ".join(missing))
    return sorted(released)


def partial_question(plan, result, joined):
    """Keep all ordinary questions, with a narrower scheduling scope when possible."""
    if (not joined or result.outcome != "needs_revision" or result.retry_self
            or result.rework_category not in {"proof","statement"} or not result.session_id
            or result.origin or result.synthetic or not result.data.get("ready_for_checks")):
        return {}
    nodes = listed_nodes(plan,result.data)
    return {"early_checks":{"nodes":nodes,"reason":result.data["ready_for_checks"]["reason"],
                            "session":result.session_id,"approval":False}}


def held_nodes(evidence):
    """None means the question cannot be isolated. Never infer assent from prose."""
    pending = evidence.get("requires_author_confirmation",[])
    if not pending:
        return set() if not (evidence.get("open_author_questions") or evidence.get("deferred_branches")) else None
    questions = evidence.get("open_author_questions",[])
    if (not evidence.get("available") or evidence.get("acceptance_inherited") is not False
            or evidence.get("deferred_branches") or len(questions) != len(pending)
            or len(set(pending)) != len(pending) or {q["assignment"] for q in questions} != set(pending)):
        return None
    held = set()
    for q in questions:
        if q.get("acceptance_inherited") is not False or q.get("outcome") != "needs_revision":
            return None
        selected = [v for k,v in q["items"].items() if k.startswith("N") and k[1:].isdigit()]
        if not all(isinstance(v, str) and v.strip() for v in selected):
            return None
        owned = set(selected)
        if len(owned) != len(selected):
            return None
        # A rejected registry proposal contributes no text or approvals. Quarantine its
        # entire controller-assigned scope, including all prerequisite consumers.
        if (q.get("category") == "inventory" and q.get("joined_as_text") is False
                and owned
                and not q.get("early_checks") and q.get("validation_error")):
            held.update(owned)
            continue
        if (not q.get("joined_as_text") or q.get("validation_error")
                or q.get("category") not in {"statement", "proof"}):
            return None
        released = q.get("early_checks")
        if not owned:
            return None
        if released is not None:
            if (not released.get("session") or released.get("approval") is not False
                    or not released.get("reason","").strip() or not released.get("nodes")
                    or len(set(released["nodes"])) != len(released["nodes"])
                    or not set(released["nodes"]) < owned):
                return None
            owned -= set(released["nodes"])
        held.update(owned)
    return held


def author_holds(result):
    """A coauthor release is scoped to its actual contributor session."""
    from ..core.review_reuse import sessions
    evidence = result["data"].get("local_evidence") or {}
    for row in evidence.get("open_author_questions", []):
        if (release := row.get("early_checks")) and release.get("session") not in sessions(result):
            return None
    return held_nodes(evidence)


def same_author(primary, continuation, session, intake):
    """Bind a new turn to the particular primary receipt, never just its job ID."""
    result = primary["result"]
    lead = result["data"]
    return bool(session and session == result["session_id"] == continuation.get("session_id")
                and continuation.get("previous_job") == "primary_draft"
                and continuation.get("previous_attempt") == primary["attempt"]
                and continuation.get("primary_draft_sha256") == primary["manifest"]["sha256"]
                and continuation.get("primary_intake_sha256") == intake == lead.get("intake_sha256")
                and lead.get("available") and lead.get("continuous") and lead.get("native_response_complete")
                and lead.get("source_only") and lead.get("acceptance_inherited") is False
                and not result.get("synthetic") and not result.get("origin"))


def joined_author(store):
    """Use the most recent real submission and preserve the primary's open questions."""
    drafts = store.completed(only={"primary_draft", "working_draft"})
    lead, later = drafts.get("primary_draft"), drafts.get("working_draft")
    if not lead:
        return None, None
    held = author_holds(lead["result"])
    if not later or not later["result"]["data"].get("available"):
        # A writing turn without a usable submission still supersedes live
        # checkpoints. Never dispatch an old source closure on its behalf.
        if later and later["result"].get("session_id"):
            return later, None
        return lead, held
    result = later["result"]
    info = result["data"]
    provenance = info.get("draft_continuation") or {}
    later_held = author_holds(result)
    if (held is None or later_held is None or result.get("origin") or result.get("synthetic")
            or not same_author(lead, result.get("continuation") or {}, result.get("session_id"), info.get("intake_sha256"))
            or provenance.get("primary_attempt") != lead["attempt"]
            or provenance.get("acceptance_inherited") is not False
            or bool(held) != bool(info.get("formal_author_required"))
            or not info.get("native_response_complete") or not info.get("source_only")
            or info.get("acceptance_inherited") is not False):
        return later, None
    return later, held | later_held


def releasable(task, context, saved):
    """Partial releases must clear the correct statement or full proof closure."""
    held = author_holds(saved["result"])
    if held is None:
        return False
    proof = bool(task.options.get("early_proof"))
    if not held and not proof:
        return True
    if (not task.options.get("early_statement_section") or "node_plan" not in context.inputs
            or task.role != ("proofs" if proof else "statements")):
        return False
    from ..core.store import Store
    from .section_statements import bound_json, validate_clearance
    plan = context.inputs["node_plan"]
    source = bound_json(plan,"controller-context.json")["task"]
    clearance = source["options"]["clearance"]
    targets = set(task.options["target_nodes"])
    if proof:
        if (clearance.get("schema") != "mpv-proof-source-clearance/1"
                or not source["options"].get("early_proof")
                or set(task.options.get("statement_owners", {})) != set(clearance["closure"])
                or set(clearance.get("node_fingerprints", {})) != targets
                or not clearance.get("review_rows") or not held.isdisjoint(clearance["closure"])):
            return False
        # Recompute proof, context, premise and citation edges on the frozen
        # wave. A statement-only clearance can never release a proof.
        store = Store(context.run)
        validate_clearance(store, Task(**source), context.inputs)
        # Check again at capture, since this plan might predate the last
        # author join or have survived an inventory repair.
        windows = {nid: clearance for nid in targets}
        if ready_for_early_checks(store, context.inputs, targets, proof_windows=windows) != targets:
            return False
    return (source["id"] == task.options["input_aliases"]["node_plan"]
            and held <= {n["id"] for n in context.inputs["inventory"]["result"]["data"]["nodes"]}
            and clearance["ready"] and not clearance.get("blockers", not proof)
            and targets == set(clearance["targets"]) and targets <= set(clearance["closure"])
            and held.isdisjoint(clearance["closure"])
            and Store(context.run).completed(only={source["id"]}).get(source["id"],{}).get("attempt")==plan["attempt"])


def unchanged_local_targets(before, after, nodes):
    """Return only nodes whose *full* local goal signatures can be submitted again.

    A changed proof (including a transitive proof impact) never transfers its
    proof bindings. An identical statement and identical goal contracts can
    still go to the compiler and two independent readers on the new graph.
    """
    from ..core.obligations import mandatory_goals, source_premises
    from ..core.policy import unique
    from ..core.revision import node_fingerprints

    if not nodes:
        return set()
    old, new = (unique(registry["nodes"]) for registry in (before, after))
    eligible = set(nodes).intersection(old, new)
    for nid in sorted(eligible):
        prior = node_fingerprints(old[nid], before)
        current = node_fingerprints(new[nid], after)
        if (prior["statement"] != current["statement"] or prior["goal_sources"] != current["goal_sources"]
                or old[nid]["scope_role"] != new[nid]["scope_role"]):
            eligible.remove(nid)
    original, required = (mandatory_goals(registry, eligible) for registry in (before, after))
    for iid in original.keys() | required.keys():
        left, right = original.get(iid), required.get(iid)
        if (left != right or unique(source_premises(before, left)) != unique(source_premises(after, right))):
            eligible.difference_update(row["node"] for row in (left, right) if row)
    return eligible


def stable_goal_selections(before, after, owners):
    """Editable target names only, for owners outside statement impact.

    A sibling step may have changed. Bind the selected use, complete source
    premise records, step and statement separately. No certificates travel.
    """
    from ..core.obligations import mandatory_goals, source_premises
    from ..core.policy import unique
    from ..core.revision import node_fingerprints

    old, new = (unique(registry["nodes"]) for registry in (before, after))
    eligible = {n for n in set(owners).intersection(old, new)
                if old[n]["scope_role"] == new[n]["scope_role"]
                and node_fingerprints(old[n], before)["statement"] ==
                node_fingerprints(new[n], after)["statement"]}
    prior, current = (mandatory_goals(registry, eligible) for registry in (before, after))

    def contract(registry, node, goal):
        sid = goal.get("step")
        step = unique(node["proof_steps"]).get(sid)
        premises = unique(source_premises(registry, goal))
        if (sid and not step) or (set((step or {}).get("premises", [])) |
                                  set(goal.get("context_ids", []))) != premises.keys():
            return None
        uses = [use for use in registry["citation_uses"] if use["node"] == node["id"]
                and use["role"] == "proof" and use.get("step") == sid]
        return step, premises, uses

    result = set()
    for iid, goal in current.items():
        if goal != prior.get(iid):
            continue
        original = contract(before, old[goal["node"]], goal)
        if original is not None and original == contract(after, new[goal["node"]], goal):
            result.add(iid)
    return result


def submitted_proofs(inventory, candidate):
    """Only *candidate* completeness. No compiler or reviewer result is inferred."""
    from collections import Counter
    from ..core.obligations import mandatory_goals, proof_targets
    from ..core.policy import unique

    if candidate["repairs"]:
        return set()
    targets = proof_targets(inventory["nodes"])
    mapped = unique(candidate["mappings"], "node")
    goals = unique(candidate["local_goals"])
    checks = unique(candidate["local_checks"])
    contexts = unique(candidate["local_contexts"])
    steps = Counter((row["node"], row["step"]) for row in candidate["proof_steps"])
    held = set()
    for iid, goal in mandatory_goals(inventory, targets).items():
        if (iid not in goals or iid not in contexts
                or any(item["mode"] not in {"original_hypothesis", "established"} for item in contexts[iid]["premises"])
                or (iid in checks and checks[iid]["outcome"] != "proved")
                or (iid not in checks and goal["kind"] not in {"citation_premise", "citation_consequence"})):
            held.add(goal["node"])
    submitted = set()
    for node in inventory["nodes"]:
        nid = node["id"]
        if nid not in targets or nid in held or nid not in mapped:
            continue
        row = mapped[nid]
        if node["kind"] == "definition":
            if row["status"] != "defined":
                continue
        elif row["status"] != "proved" or not row["proof"]:
            continue
        if node["scope_role"] == "target" and any(steps[nid, step["id"]] != 1 for step in node["proof_steps"]):
            continue
        submitted.add(nid)
    return submitted


def ready_for_early_checks(store, inputs, offered, *, proof_windows=None):
    """Predict local transfer failures for grouping only. Never authorize an item here."""
    from .section_clearance import SectionEvidence
    from .section_statements import bound_json
    from ..core.obligations import mandatory_goals
    from ..core.revision import impact

    saved, held = joined_author(store)
    if not saved:
        return None
    if held is None:
        return set()
    result = saved["result"]
    draft = result["data"]
    receipt = draft.get("working_statements")
    if (not receipt or not draft.get("native_response_complete") or not result.get("session_id")
            or result.get("synthetic") or result.get("origin") or not draft.get("source_only")
            or draft.get("acceptance_inherited") is not False
            or draft.get("intake_sha256") != inputs["intake"]["manifest"]["sha256"]):
        return None
    original = store.committed_attempt(receipt["source_attempt"])
    require(original and original["manifest"]["sha256"] == receipt["source_manifest"]
            and digest(original["result"]["data"]) == receipt["inventory"],
            "Missing source for the joined section preview.")
    base = original["result"]["data"]
    current = inputs["inventory"]["result"]["data"]
    if not held <= {row["id"] for row in current["nodes"]}:
        return set()
    candidate = bound_json(saved,receipt["candidate"])
    mapped = {row["node"] for row in candidate["mappings"]}
    goals = {row["id"] for row in candidate["local_goals"]} & {row["id"] for row in candidate["local_contexts"]}
    delta = impact(base,current)
    excluded = {r["node"] for r in delta["statement"]}
    reopened = {r["node"] for r in delta["proof"] if r["node"] in offered} - excluded
    if proof_windows is not None:
        # Split a mixed group before its immutable task ID is assigned. A
        # changed proof or open question only withholds its dependency cone.
        from ..core.obligations import proof_targets
        proved = submitted_proofs(current, candidate)
        denied = (held | excluded | {r["node"] for r in delta["proof"]}
                  | (proof_targets(current["nodes"]) - proved))
        return {n for n in set(offered) & proved
                if denied.isdisjoint(proof_windows[n]["closure"])}
    evidence = SectionEvidence(inputs)
    excluded.update(reopened - unchanged_local_targets(base, current, reopened))
    excluded.update(goal["node"] for iid,goal in mandatory_goals(current,set(offered)).items() if iid not in goals)
    return {n for n in (set(offered) & mapped) - excluded
            if held.isdisjoint(evidence.closure(n,statement_only=True))}
