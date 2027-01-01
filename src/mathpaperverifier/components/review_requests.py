"""Bind independent readers to scoped evidence and explicit review obligations."""
from .worker_tools import stage_tool, work_command
from ..core.contracts import write_json
from ..core.policy import data, finding_owners, payload_path
from ..core.schemas import SCHEMAS
from .briefs import CONTRIBUTION_KIND_REVIEW


def review_parts(request, task, context, *, lookup, synthetic, translation_index):
    if task.role == "backtranslation":
        request.update(manuscript=None, scope="lean-only", targets=[], previous_attempts=[], batch=None)
        if not synthetic:
            request.update(required_nodes=[], proof_route_nodes=[], check_novelty=False)
            request["task"] = {**request["task"], "dependencies": ["interface_checks"],
                               "options": {"review_partition": bool(task.options.get("review_partition"))}}
        if lookup:
            request["lean_definition_index"] = lookup
            request["instructions"] += (
                "\nlean-definitions.jsonl indexes lean-support.json as [name,kind,exact Lean snippet or null]. "
                "Use it to locate definitions together. Look up the relevant full records by key for elaborated "
                "types, generated declarations, missing snippets, body terms and dependencies. Avoid printing "
                "the whole expression archive. An absent snippet conveys no mathematical information.")
        if translation_index:
            request["translation_index"] = "translation-index.json"
            request["translation_preflight"] = {
                "command": work_command(context.work, "preflight-translation"),
                "append": "candidate JSON path relative to your working directory"}
            request["instructions"] += (
                "\nRead lean-only-packet.json with translation-index.json. Rows give [alias, kind, key, Lean name]. "
                "Use {packet_sha256: index sha256, readings: [[alias, natural-language text], ...]}. "
                "Copy the exact string alias. For adjacent formulas, compare each alias with its actual Lean "
                "type, signs, variable order and bound values before returning. Never assign by row position. "
                "Translate every item separately, including each local goal. Keep hypotheses and quantifiers explicit. "
                "Run translation_preflight with your candidate before returning. Recheck any identical readings "
                "against their Lean signatures. Keep them if accurate. This check never judges mathematical meaning.")
        if task.options.get("review_partition"):
            request["instructions"] += (
                "\nThe default Lean support contains the recorded dependency closure of your assigned declarations. "
                "Use lean-support-full.json if a source alias, coercion, or supporting declaration is absent. "
                "The complete packet also contains only compiler-derived Lean evidence.")
    if part := task.options.get("statement_review_part"):
        request["instructions"] = (
            "Independently compare the original and actual compiled Lean statements. Review the model, construction, "
            "scope, quantifiers, clauses, nonvacuity, and every assigned local goal in its available context. "
            "A separate role handles the round trip. Complete exactly your direct checklist."
            if part == "direct" else
            "Independently compare the blind back-translation with the exact original source and the compiled Lean, "
            "including the relevant local goals. Decide whether the natural-language round trip preserves the source "
            "meaning or exposes a difference. Complete exactly the round-trip checklist with item-specific evidence. "
            "Another independent role reviews the direct correspondence and local admissibility.")
    if task.options.get("approved_written_items"):
        request["instructions"] += (
            "\nThe original proof and source-step checks for approved_written_items already have independent judgments "
            "for this exact graph. Its verdicts will be added by the controller. Review all assigned Lean route, dependency "
            "difference, local check and repair rows against the actual compiled evidence. For each approved item, enter valid "
            "in original_proof if you find no reason it needs renewed scrutiny. Report any disagreement as needs_revision "
            "with the original step, assumptions and checked effect. Follow the ordinary full checklist for other items.")
    if task.options.get("review_partition"):
        request["instructions"] += ("\nThis is one independent review scope of a larger checked Lean candidate. "
            "Adjudicate all your assigned rows and goals. The adjacent manuscript items and Lean prerequisites can inform your judgment. "
            "Start with the projected source and Lean packets for your assignment. For the full prerequisite records, "
            "use full_result_file beside the relevant packet and the original text in the source view. "
            "Do not repeat other assigned scopes.")


def final_assignment(request, task, *, dependency_groups, final_part, final_scope):
    if final_part:
        scope_instructions = {
            "literature": "Verify the original historical results, statements, proofs and publication dates in the assigned evidence. Check the attached primary-source references and, when supplied, the isolated comparison. Keep research novelty judgments bounded by the documented material. Where the exact earlier publication explicitly gives a conjecture or a conditional proposal, assess whether the recorded comparison accurately limits the old result. That documented limitation can be confirmed with a primary-source locator. Use unresolved when the assigned historical judgment itself cannot be made from the evidence.",
            "citation_sources": "Verify provenance and the exact result in the selected accessible edition for the assigned uses. For assigned background uses assess whether the original use is genuinely background. The program sends proof-relevant applicability separately after the final Lean check.",
            "citation_application": "Verify that current premises establish the precise cited hypotheses and that the cited result yields the needed conclusion. Check the actual Lean and exact local certificate for each assigned proof-relevant use.",
            "correspondence": "Assess the assigned items against the exact original and current checked Lean. Review statements, original proofs, proof routes, repairs, and dependency differences. Concentrate on disagreements, changed methods, and mathematical consequences. Use the current evidence to verify or overturn earlier determinations. The whole-report reviewer separately verifies presentation.",
            "report": "Independently review the fixed report as a whole. Check the scope, verdicts, links, original proofs versus Lean routes, citations and novelty, repairs, and machine checks against their bound evidence. Report display defects as blocked. Check all remaining assigned mathematical rows. This whole-report inspection is required even when the controller retains every mathematical row." + CONTRIBUTION_KIND_REVIEW,
        }
        if final_part == "literature":
            scope_instructions[final_part] += (
                " Read common documents together, preserving every assigned contribution and every locator. "
                "Check printed proofs and any proposed corrections separately. Identify all defective steps, "
                "their effect and their exact uses. Never label a faulty proof valid because a repair exists. "
                "If a record or conclusion needs correction, request revision and specify what must change. "
                "For a finding confined to a single earlier work set kind=literature, scope=contribution, "
                "identify the contribution and its node, and set component to prior: followed by its full "
                "assigned prior_statement item (contribution ID/prior ID). Set component=null if the issue "
                "can affect the whole claim or the scope is uncertain. Keep the original finding and evidence. "
                "A documented historical defect can close only with an explicit finding, exact evidence, "
                "a settled assessment of the effect and no unresolved obligations. Retain adverse judgments "
                "in completed_with_findings. Missing evidence or unresolved effects must remain open.")
        if task.options.get("final_assignment") == "interfaces":
            scope_instructions["report"] = (
                "Independently classify every assigned interface revision. Compare original definitions and claims "
                "to both actual Lean versions and the changes recorded in the fixed report. Flag mismatches, "
                "unsupported classifications and display defects. The lead separately reviews the entire report.")
        request["instructions"] = (scope_instructions[final_part] +
            " Start with review-evidence.json. It contains your assigned evidence and exact source locations. "
            "Follow shared_evidence and unit references within that packet. Select relevant entries using their IDs. "
            "Inspect the full source, Lean or report where judgment requires it. Submit precisely the rows named "
            "in review-template.json. For clear items, use a short item-specific reason with an evidence locator. "
            "Give detailed evidence for disagreements, gaps and revisions. For the report, the browser-check "
            "receipt covers only its enumerated navigation and fields, and can be used in your independent inspection.")
        if segment := task.options.get("final_assignment"):
            request["instructions"] += f" Use {segment}- as the prefix of new finding IDs to avoid cross-worker collisions."
    elif final_scope:
        from .final_review import FOCUS
        request["instructions"] = (
            FOCUS[final_scope[0]]
            + " The controller combines separate independent reviews of the same fixed report. "
              "Submit exactly the checks and interface decisions in your review-template.json. "
              "Give a concrete evidence-backed judgment per assigned row and report any finding or needed revision. "
              "For clear rows, a short row-specific judgment with the exact source or Lean evidence is sufficient. "
              "Use detailed explanations for gaps and requested changes. Inspect the machine receipts instead of repeating "
              "completed builds, scans or replay unless you find a specific inconsistency in evidence. "
              "Use reader-data.json to find the bound original sources and Lean evidence, then inspect their presentation in report.html. "
              "When the report_draft display_check passed for the exact report, reuse its enumerated browser coverage. "
              "Review the presentation of the assigned judgments and investigate any additional issue specific to the paper. "
              "Report display-only defects as blocked with the affected report view and evidence ID. "
              "Select mathematical rework only when a bound source, Lean, citation, or literature record needs a substantive change."
            + (CONTRIBUTION_KIND_REVIEW if final_scope[0] == "manuscript" else ""))
    if dependency_groups:
        request["dependency_review_groups"] = "dependency-review-groups.json"
        comparison_target = "current machine and source evidence" if final_part == "correspondence" else "actual report and current evidence"
        request["instructions"] += (
            f"\nCompare each supplied dependency review group with the {comparison_target}. Its collected rows already have "
            "exact-snapshot, independent proof judgments. Confirm a group by its exact hash with your own reason only if every row remains "
            "applicable and matches the bound evidence. For each group you cannot confirm, fill all its separate rows from explicit-review-template.json. "
            "Give each remaining ungrouped item a separate judgment. The program checks exact final coverage; this shortcut does not approve any other aspect.")
    if request["fresh_manuscript"]:
        request["instructions"] += ("\nThis run starts from the original manuscript and a blank managed Lean scaffold. "
            "Do not read or reuse paper-specific Lean, inventories or review judgments from earlier runs or conversations. "
            "Use this run's inputs, new work and public literature and library results. "
            "Start from the supplied evidence and executable preflight tools. Look up controller internals only to diagnose a specific reported error.")


def review_packets(request, task, context, *, argument_packet, book_reader, graph_changes, review_index,
                   synthetic):
    argument_book = None
    if review_index:
        from . import graph_delta, argument_book as book
        from .compact_judgments import response_guide
        graph_file = request.get("graph_brief") if task.role == "graph_review" else None
        if graph_file:
            from .graph_brief import index_graph_request
            index_graph_request(context.work, request, review_index)
        request["review_brief"] = response_guide(context.work, task.role, SCHEMAS[task.role], review_index,
                                                 assignment_file=graph_file,
                                                 read_only=request.get("source_reader_only",False))
        request["review_index"] = "review-index.json"
        if task.role == "written_proof_review":
            request["written_checklist_sha256"] = review_index["sha256"]
            request["review_preflight"] = {
                "command": work_command(context.work, "preflight-review-candidate"),
                "append": "candidate JSON path relative to this task directory"}
            request["instructions"] += (
                f"\nJudge all {len(review_index['rows'])} rows in review-brief.json once each. "
                "Copy its checklist_sha256 and give checks as [integer id, decision, source-located reason]. "
                "Include one overall reason. The full alternative uses the exact pairs in review-template.json. "
                "Do not invent IDs or aspects from the source inventory. It provides evidence, not extra rows. "
                "Run review_preflight before returning. Preserve all mathematical doubts or objections. "
                "Do not decide Lean fidelity here.")
        elif not book_reader:
            request["instructions"] += (
                "\nRead review-brief.json for the assignment or its exact line range and the compact reply fields. "
                "Use the primary evidence for each mathematical judgment. Consult the full schema for field constraints.")
            request["instructions"] += (
                "\nUse the shorter review transport with checklist_sha256 from review-index.json. "
                "Write each explicit check as [id, decision, reason] with the integer id in that file. "
                "Give a short, specific reason with the evidence location for each judgment. "
                "The controller expands the IDs; no omitted check is inferred. "
                "When an exact dependency group is confirmed, omit just the rows covered by that separate confirmation. "
                "Use the regular per-item review-template fields for findings. " +
                ("This review has no Lean proof. Do not anticipate a route or repair verdict. Leave "
                 "proof_assessments and repair_decisions empty. Check every assigned source inference and "
                 "report all defects here. Dedicated independent written and Lean proof reviews follow."
                 if task.role == "graph_review" else "Use the template for assigned proof assessments."))
        if task.role == "graph_review":
            if graph_file and not book_reader:
                request["instructions"] += (
                    "\nThe first line of graph-brief.jsonl indexes the numbered checklist and evidence by line range. "
                    "Read the relevant evidence and source for every assigned ID. Revisit ranges by section as needed. "
                    "graph-assignment.json preserves the complete original assignment. Do not reread duplicate copies.")
            command = work_command(context.work, "preflight-graph-review")
            request["graph_review_preflight"] = {"command": command, "append": "candidate JSON path relative to your working directory"}
            if graph_file and not synthetic:
                from .graph_author import navigation, guide_for
                navigation(context.work, review_index)
                stage_tool(context.work, "review")
                request["review_navigation"] = "review-map.jsonl"
                request["instructions"] += "\n" + guide_for(
                    request.get("source_reader_only", False), bool(argument_packet), changes=bool(graph_changes),
                    paths=bool(graph_changes and graph_changes.get("paths")))
                if argument_packet:
                    argument_book = book.write(context.work, argument_packet, payload_path(context.inputs, "intake", data(context.inputs, "intake")["view"]), inputs=context.inputs)
                    request["argument_book"] = argument_book
                    request["instructions"] = book.instructions(request["instructions"])
            if not synthetic and graph_file:
                request["instructions"] += (
                    " Inspect preflight census_location_cues even on ok. Prefer exact check IDs over "
                    "positional aliases. Reconcile nonlocal locations, including related matches, "
                    "without treating a nearby check as a verdict.")
            if book_reader:
                request["instructions"] += book.response_instructions(graph_changes)
                if graph_changes:
                    request["graph_context_changes"] = graph_delta.PACKET
                    request["graph_context_brief"] = graph_delta.BRIEF
            else:
                request["instructions"] += (
                    "\nBefore submitting, use graph_review_preflight to check exact IDs, ownership of local checks, and agreement of the verdict with the individual decisions. "
                    "Run it for needs_revision as well. Each finding.node must identify the affected registered item "
                    "in checks_by_node. Section and observation IDs do not own findings. Retain the exact source. "
                    "Fix mechanical discrepancies and rerun the preflight in this session. Never invent a link. "
                    "An already_verified locator diagnostic points to the existing physical range. Reassess the affected checks before submitting. "
                    "The command is ready to run with the candidate path appended. If a required check is absent, record that "
                    "gap against the original source. Do not substitute another node's local check. "
                    "The controller independently validates source bindings and enforces the full graph and session requirements.")
                request["instructions"] += (
                    "\nFor each coverage row whose ID refers to a census observation, use a combined census_matches row "
                    "[id, decision, reason, matched_node_or_null, local_check_ids, match_reason_or_null]. "
                    "Use a null last field when the coverage and match have the same reason. Keep the other checklist rows "
                    "in checks and each finding in its own record. The controller reconstructs the exact separate judgments.")
                if graph_changes:
                    request["graph_context_changes"] = graph_delta.PACKET
                    request["graph_context_brief"] = graph_delta.BRIEF
                    request["instructions"] += (
                        "\nFor changes read the argument book's earlier_group records with their linked context_lines. "
                        "Without a book use graph-context-brief.jsonl. Full records are in graph-context-changes.json. "
                        "For local_reviews give separate local evidence and for reopened_roles recheck the listed "
                        "uses against census_rereading. Read the named issues in prior-graph-findings.json and the current source, "
                        "explain their effect on the particular role, and decide each occurrence afresh. "
                        "For changes marked exclusions compare the complete prior and current exclusion lists, including "
                        "newly covered passages, with the manuscript. A null node means this is a scope change. "
                        "Reassess the effect on each assigned row and explain it explicitly. "
                        "For upstream changes, compare each changed statement "
                        "once, then check its effect on EACH listed consumer against the manuscript, its previous rationale, "
                        "the new dependencies and all objections. No decision is inherited for these rows. "
                        "For sections read the entire disputed sections and every listed finding. Explain separately "
                        "how the coverage issue bears on each assigned item, including identical bindings. "
                        "If the same specific explanation applies to several rows in one group, set context_sha256 to the "
                        "packet sha256 and include context_reviews: [{group, reason, rows: [{id, decision}]}]. "
                        "Give the exact numbered IDs and re-decide each explicitly. This affirms its previous item reason "
                        "and census match including certificate IDs in addition to your new evidence. "
                        "If alternative_support is shown, compare BOTH readings and explicitly select support even "
                        "when keeping the first. Use an individual r.match if unsure. "
                        "For witness_basis use "
                        "r.context(group,reason,rows,witnesses={id:(checks,why)}). Give each new selection's "
                        "precise evidence. If context changed, explain the entire change and check the claim "
                        "again under the current premises. Never infer approval from either earlier selection. "
                        "The current explanation replaces the earlier rationale for that item. "
                        "Omit those IDs only from checks and census_matches. Provide regular explicit rows for exceptions, "
                        "new matches, any uncertainty, different judgments or missing evidence. Never assume that adding "
                        "a prerequisite preserves the claim. All IDs, changed or unchanged, require current review.")
    return argument_book


def review_constraints(request, task, context, *, assigned_checks, final_part, review_index, synthetic):
    focus = None
    if task.role in {"statement_review", "proof_review", "final_review"}:
        from .review_packets import dependency_focus
        if focus := dependency_focus(task.role, assigned_checks, context.inputs):
            request["dependency_focus"] = "dependency-focus.json"
            write_json(context.work / request["dependency_focus"], focus)
            request["instructions"] += (
                "\nRead dependency-focus.json for the exact original passages and compiled paths assigned to you. "
                "Each edge key completes item_prefix + '/' + key. Read edge_columns, look up source and statement "
                "IDs in passages and path IDs in paths. Inspect shared evidence once and decide each check ID.")
        if any(aspect.endswith("dependency_difference") for _, aspect in assigned_checks):
            request["instructions"] += (
                "\nResolve each dependency discrepancy separately. Distinguish type, definition, proof body and "
                "mere context. An owner path cannot locate an inference inside a shared theorem. Check the exact "
                "step and original route. Explain any unfolding, implicit argument or alternate path. "
                "Only a supported consistent/valid explanation can clear a difference on a passing review. "
                "Use a source-bound finding or request correction for a changed method, uncertainty, missing "
                "evidence or a bad graph. Never change the manuscript graph to follow the Lean proof.")
    if review_index and task.role in {"statement_review", "proof_review", "final_review"}:
        if not synthetic:
            from .review_pairs import attach
            attach(task, context, request)
        command = work_command(context.work, "preflight-review-candidate")
        request["review_preflight"] = {"command": command, "append": "candidate JSON path relative to your working directory"}
        request["instructions"] += (
            "\nRun review_preflight before submitting. Its exact checklist and verdict diagnostics identify adverse rows. "
            "Keep their evidence and meaning, and reconcile any incompatible overall verdict or missing findings.")
        if task.role == "final_review":
            owners = finding_owners(data(context.inputs, "inventory"),
                                    data(context.inputs, "literature") if "literature" in context.inputs else {},
                                    assigned_checks, citations=(final_part or "").startswith("citation_"),
                                    submitted=data(context.inputs, "citations").get("uses") if "citations" in context.inputs else None)
            request["finding_owners"] = "finding-owners.json"
            write_json(context.work / request["finding_owners"], owners)
            request["instructions"] += (
                " Use finding-owners.json to bind prior or citation objections to the assigned occurrence, "
                "contribution and node. Include every substantive issue even when a binding needs correction.")
        if task.role == "proof_review":
            nodes = data(context.inputs, "inventory")["nodes"]
            targets = set(task.options.get("target_nodes") or [node["id"] for node in nodes])
            request["proof_repair_inventory"] = "proof-repair-inventory.json"
            write_json(context.work / request["proof_repair_inventory"], {
                "nodes": [{key: node[key] for key in ("id", "kind", "scope_role")} for node in nodes if node["id"] in targets],
                "repairs": [row for row in data(context.inputs, "proofs")["repairs"] if row["node"] in targets],
            })
            request["instructions"] += (
                "\nThe proof-review preflight checks whether the actual proof author's frozen records support your "
                "route classification. If a required repair or alternative-proof record is absent, preserve your "
                "independent judgment and request proof rework for that exact item. The proof author supplies the "
                "Lean evidence, and an independent reviewer assesses it after verification.")
    return focus


def adjudication(request, task, context):
    if dispute := context.config.get("adjudication"):
        prior = "dispute-request.json"
        if dispute.get("review_sites"):
            from ..core.disputes import dispute_brief
            prior = "dispute-brief.json"
            write_json(context.work / prior, dispute_brief(dispute))
        request["adjudication"] = {"prior": prior, "output": "adjudication.json",
                                    "attempt":dispute["attempt"], "issues":[r["id"] for r in dispute["issues"]]}
        mandate = ("Complete all assigned readings and impact decisions yourself."
                   if task.options.get("adjudication_scope_sha256") or task.options.get("localized_adjudication")
                   else "Complete the normal full review yourself.")
        request["instructions"] += (
            f" This is an independent adjudication. Read {prior} as evidence only, including "
            "the objections and the exact input references. Check the current author's responses and "
            f"original sources. {mandate} In addition write adjudication.json "
            "as an object with attempt (the supplied prior review attempt) and decisions (one object per "
            "disputed ID containing exactly id, decision, evidence, reason, effect). Give a precise "
            "evidence locator and the impact on the manuscript. decision must be resolved, confirmed_finding "
            "or unresolved. Carry adverse findings into the normal review. If a material issue remains "
            "unresolved, return blocked. Never infer validity from repetition. Confirmed original_step findings "
            "need the exact node and step with kind proof and scope proof_step. For a completed review write "
            "adjudication.json before the final review preflight so it can compare each decision with the review.")
        if context.config["adjudication"].get("linked_citation_return"):
            request["instructions"] += (
                " A prior final review returned these source objections before the latest author response. "
                "Judge every occurrence separately, even if the same document serves several uses. "
                "Inspect linked_citation_return and all current evidence, including any new supplementary documents. "
                "Repeated use of one primary file is not proof of the cited edition or of an error. "
                "Distinguish a confirmed mistake from missing primary evidence.")
        if task.role == "graph_review":
            request["instructions"] += (
                " For each adverse census row identify the matched registered owner and the disputed source "
                "occurrence. For an unmatched clause, risk or step, locate the defect on the matched parent. "
                "For a reference check the exact target and occurrence, including the key inside grouped citations. "
                "Reconcile all owner and location diagnostics together before returning. An inventory defect "
                "requires revision even when its existence has been confirmed by adjudication.")
