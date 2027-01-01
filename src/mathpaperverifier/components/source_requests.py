"""Build registry, source-location and independent graph-reading requests."""
import json
from .worker_tools import attempt_command, stage_tool
from ..core.contracts import digest, load_json, require, write_json
from ..core.policy import data, payload_path


def prior_feedback(request, task, context, *, census_recheck, resumed_candidate):
    if task.role == "interface_draft" and "inventory" not in context.inputs:
        request["instructions"] += (
            "\nThis checklist contains original passages and the committed independent census observations. "
            "Use them to write source-located models, definitions, and local propositions. Use the observed IDs in your guide. "
            "The official inventory, local goal IDs and final dependency graph will be assigned after graph review.")
    if census_recheck:
        # The routed graph objection and the registry author's proposals
        # are not evidence for a blind reading of the original passages.
        request["previous_attempts"] = []
        request["source_census_recheck"] = "census-recheck.json"
        request["instructions"] += (
            "\nA prior independent census is supplied in census-recheck.json. Reread the assigned original passages independently. "
            "Use prior_census as the exact base of a complete candidate. Append separate observations only when the source supports them. "
            "The supplement is scoped. Each new observation's primary source must overlap at least one allowed_lines "
            "interval of the same file. Check every assigned passage. Do not expand spans to include adjacent claims. "
            "Mention separate out-of-scope discoveries in your explanation. Run source_preflight on your final candidate. "
            "Preserve existing observations, section entries, exclusions, and every reference outside reference_targets. "
            "Each reference_target number is 1-based. Reread that exact occurrence in context. Decide independently "
            "whether it contributes to a statement, supplies a proof premise, or gives background such as attribution. "
            "For each assigned reference keep its index, source and target fixed, choose role, and provide a new "
            "source-based reason even if retaining the old role. A disagreement is not an instruction to change it. "
            "If allowed_lines is empty, append no observations. If no new observation is warranted, keep all nodes.")
    if resumed_candidate:
        request["revision_draft_source"] = {key: resumed_candidate[key] for key in ("attempt", "source_sha256", "unaccepted_candidate")}
        request["instructions"] += (
            "\nThe working Lean tree and candidate template contain your same-assignment submission from the previous attempt. "
            "Read the new findings, patch the affected code and evidence, and preserve the unrelated work. "
            "The submitted candidate still undergoes the ordinary compiler checks and independent reviews.")
        if resumed_candidate["candidate"]["repairs"]:
            request["instructions"] += (
                " Recheck every retained local repair against the original and current Lean fragment. "
                "Update shifted spans, proof names and impact. No previous classification is approved by this handoff.")


def inference_assignment(request, inputs, assigned):
    """One review per owner, within the existing dependency reader's batch."""
    plan = data(inputs, "inventory_checks").get("inference_plan", {})
    from ..core.obligations import grouped_inferences
    pending = grouped_inferences(plan, assigned)
    if pending:
        request["inference_coverage"] = pending
        request["instructions"] += (
            " Read inference_coverage as one batch. In the existing dependencies reason per owner "
            "explain which steps share a local proof (name the checks) and which are connective "
            "or fully covered by their mandatory mappings. Group steps when the same reason applies. "
            "A positive judgment covers ALL listed steps. For any gap or uncertainty return a "
            "located inventory finding naming the step. A formula alone cannot prove a derivation.")


def graph_assignment(request, task, context, *, argument_packet, book_reader):
    if task.options.get("graph_review_scope"):
        from .graph_review import compact_reading_packet, reading_packet, reference_reading
        from .graph_brief import page_index

        if pages := page_index(context.inputs):
            request["rendered_pages"] = "frozen-pages.json"
            write_json(context.work / request["rendered_pages"], pages)
            request["instructions"] += (
                "\nUse frozen-pages.json for exact intake paths to every numbered physical page. "
                "Search its text file for navigation. Read the rendered image for the actual formula, "
                "layout and continuation. These are already rendered, so no PDF utilities are needed. "
                "A text match alone is never evidence of the typeset mathematics.")

        request["assigned_source_evidence"] = "graph-review-evidence.json"
        if task.options.get("retained_clause_context"):
            request["instructions"] += (
                "\nFor assigned compound clauses, census-matching.json lists the independent siblings' retained certificate IDs. "
                "Choose a distinct certificate for each clause. If a prior allocation is mathematically wrong, "
                "return a source-located inventory finding naming the owner, clause and certificate for fresh review.")
        packet = reading_packet(context.inputs, set(map(tuple, task.options["assigned_graph_rows"])))
        if gaps := task.options.get("reconcile_graph_nodes"):
            request["source_coverage_gaps"] = gaps
            request["instructions"] += (
                "\nA previous independent pass checked each assigned source observation but left these registry items "
                "without a matching observation. Inspect each exact original span and the nearby observations in the packet. "
                "Map one to a registry item only when the original meaning supports it. Keep every other legitimate mapping "
                "and report a source-located finding when an item or independent observation needs revision.")
        intake = data(context.inputs, "intake")
        packet, passages = compact_reading_packet(packet, payload_path(context.inputs, "intake", intake["view"]), index_all=bool(argument_packet))
        from .graph_review import write_review_brief
        request["graph_brief"] = write_review_brief(task, context, packet, passages)
        request["assigned_source_passages"] = "graph-review-passages.jsonl"
        (context.work / request["assigned_source_evidence"]).write_text(
            json.dumps(packet, ensure_ascii=False, sort_keys=True, indent=0, separators=(",", ":")) + "\n", encoding="utf-8")
        with (context.work / request["assigned_source_passages"]).open("w", encoding="utf-8") as output:
            for key, span in passages.items():
                output.write(json.dumps({"passage": key, **span}, ensure_ascii=False, separators=(",", ":")) + "\n")
        if book_reader:
            from . import argument_book as book
            request["instructions"] += book.source_guide()
        else:
            request["instructions"] += (
                "\nStart with graph-brief.jsonl and review-brief.json. Full graph-review-evidence.json is available. Each passage ID links to one exact "
                "original excerpt in graph-review-passages.jsonl. Use the file and line reference to read extended context. "
                "A proof step with a passage and reading ID references shared_proof_passages. The named owner identifies "
                "the source location and each use identifies its own mathematical item. For proof_passage_uses, check "
                "all the proposed readings and the availability of their exact premises in each use. If the readings "
                "conflict or repeat one inference with inconsistent premises, request a located registry revision. "
                "A confirmed shared passage can contain distinct justified applications. "
                "For inventory assess registered source items, locations, claims, proof coverage and local goals. "
                "For dependencies assess the roles of edges and the precise premises used. "
                "The verified file and physical page ranges in pdf_anchors are authoritative for navigation. "
                "The raw inventory PDF page is only a start pointer. A verified multi-page range is not missing its later pages. "
                "For a locator-only discrepancy, give pdf_locator_parts and the exact file, start_page and end_page "
                "for each part in pdf_locator_ranges on a separate source finding. Use separate findings when the proof "
                "and statement have different source excerpts even on the same line. Check the rendered source yourself "
                "if the authoritative range appears wrong. "
                "An unresolved automatic anchor is a request to inspect the frozen page. Confirm an accurate authored location "
                "from its actual PDF content and report a locator finding when the recorded location is missing or wrong. "
                "Give the exact intended primary passage. For a narrower proof range, use the full already registered proof-source span "
                "that contains all inferences of this item. Record other missing or differently scoped proof content as a registry finding. "
                "For assigned reference occurrences, reference_context shows the owner and the consuming proof passages. "
                "If embedded_input is present, check the printed item, the precise definition or construction inside it "
                "and the actual use separately. Determine whether the part suffices or the lemma itself is needed too. "
                "A premise_origin_bindings entry supplies the original place of use and the defining passage reached by its exact TeX reference. "
                "Review those two passages together for the actual input fact and its applicability. Report a finding if the registered pair fails to establish the fact. "
                "The full frozen inventory is available in request.json under inputs.inventory.result_file. "
                "Use the complete source and registries for surrounding "
                "definitions, proof context and scope judgments. Review your assigned original passages and their graph links. "
                "Match or exclude exactly the observations listed in review-template.json. "
                "The candidate scope and premise differences identify evidence to inspect. Decide each difference from the original source. "
                "Census location candidates list enclosing source spans. Establish the mathematical identity or exclusion yourself. "
                "Include direct and indirect dependencies, scope and unresolved edge differences that touch your assignment. "
                "Other independent reviewers check the rest of the manuscript. If you find an omission, locate it precisely and request an inventory revision. ")
        if task.options.get("adjudication_scope_sha256"):
            request["source_reader_only"] = True
            request["instructions"] = request["instructions"].replace(
                "Other independent reviewers check the rest of the manuscript. ",
                "You alone decide every open dispute, including global scope. ").replace(
                "Map every census observation", "Map every assigned census observation")
        elif task.options.get("source_reader_only"):
            request["source_reader_only"] = True
            if not book_reader:
                request["instructions"] += (
                    "\nYou independently check the manuscript and the registry. A different worker authors "
                    "corrections. For EVERY defect return needs_revision and a located finding, without "
                    "registry_edits. Identify the exact owner, source, affected step, clause, premise, use "
                    "or certificate, as applicable. Give the mathematical reason and required effect, including "
                    "the actual hypotheses or earlier result and where consumed. Flag omissions even outside "
                    "your assignment. Report ambiguities explicitly. Keep separate errors separate, identifying "
                    "a repeated issue once with every affected occurrence. Use pdf_locator_parts and "
                    "pdf_locator_ranges for page problems as usual. Check all assigned rows and objections.")
        elif reference_reading(task.options["assigned_graph_rows"]):
            request["instructions"] += (
                "\nYou are the independent reference reader. For every assigned occurrence check the actual "
                "antecedent, role, precise place of consumption and scope. Inspect any related local claim, "
                "its proof steps, premise bindings and permissions. Report ALL defects even when outside your "
                "checklist, including missed goals, unresolved readings, wrong edges and disagreements with "
                "prior findings. Return needs_revision for a defect. Record the owner, step or component, "
                "exact original passage, current role, mathematical issue and required effect in a located "
                "finding. Leave registry_edits empty. A separate author writes the replacement using those "
                "findings. Continue to use pdf_locator_parts and pdf_locator_ranges for page issues.")
        else:
            request["instructions"] += (
                "For a further exact passage needed to interpret an existing premise, use add_premise_support to preserve its primary passage and specify the extra passage's role and reason. "
                "For a precise correction, include registry_edits in the finding. Use add_dependency of an existing target with its verified role, "
                "attach_premise of an existing premise to its exact consuming step, or rebind_premise for an existing consumed premise "
                "with its previous source span, a corrected claim, and exact replacement source span. Use register_check with the finding's original source and inference. "
                "If an earlier fact is recorded under a different item, attach_premise cannot transfer its scope. Where original context supports it, "
                "use register_premise with a distinct record owned by the consuming item, the exact source and available mathematical dependencies. "
                "The outer edit.step identifies where the fact is used. The inner premise.step identifies where it was introduced. "
                "A definition or earlier result cannot originate at its consuming step. Use an actual earlier step, or null when the fact "
                "was available independently. If the origin is ambiguous, keep the finding and omit the optional edit. "
                "Use detach_premise with the exact existing step and premise if an earlier result or hypothesis was incorrectly attached to the inference. "
                "Use correct_check_claim to change only a registered check's formula or claim; specify the exact old claim and the original check passage and inference. "
                "Use extend_check_dependencies to append existing mathematical dependency nodes to one local check. Give the exact previous list, additions and the original check passage and inference. "
                "If a target is absent from both the owning item's statement and proof dependency lists, pair the extension with add_dependency and the verified role. "
                "Use remove_dependency for a reviewed excess edge by exact target and role. Include any needed premise or reference corrections in the same finding. "
                "Use remove_check_dependencies to remove an unused local permission. Give the exact certificate passage, current list, and entries to remove. "
                "Use reclassify_cross_reference for one exact non-local TeX command and target. Give its former role, revised role, resolved node and the evidence for the new role. "
                "Return reasoning and source for each finding. "
                "The controller validates the combined proposal and sends the revised registry for fresh review.")


def registry_packets(request, task, context, *, pointers, rework_basis, source, synthetic, view):
    from . import registry_edits
    request["source_index"] = "source-index.json"
    preflight = attempt_command(context, "preflight-source-candidate")
    if task.role == "inventory_partition":
        preflight += ["--region", str(task.options["source_partition"]["index"])]
    request["source_preflight"] = {"command": preflight, "append": "candidate path relative to your working directory"}
    request["instructions"] += (
        "\nStart with source-index.json. Its text files already have exact line numbers and it links the rendered PDF. "
        "Use compact source pointers in the JSON: {\"file\":1,\"lines\":[25,27]} binds all three exact source lines. "
        "Add an exact unique quote within those lines when the identified passage is only part of a line. "
        "Select the smallest source range that supports the particular judgment. Use the regular span only when necessary. "
        "The controller recovers the exact excerpt and character offsets from the frozen files. Disregard generated line prefixes when quoting. "
        "Use the machine-extracted environment and cross-reference candidates to cover the source; decide their actual meaning yourself.")
    if pointers.references:
        request["instructions"] += (
            " In each reference row, use occurrence with the exact cross_reference_candidates ID. "
            "Supply the owning node, role, reason and resolution fields. The controller supplies the command, target and source span. "
            "For a non-citation ref or eqref set use=null. Record the premise ID in the consuming proof step. "
            "For citations, use the exact citation_uses ID. Bind an external result by citation_uses.external, "
            "the consuming step and context premise IDs. Never list an external ID among local node dependencies.")
    if task.role == "inventory_partition":
        from .inventory_first_pass import window_notations
        plan = load_json(context.work.parent / "inventory-assembly-plan.json")
        request["inventory_region"] = task.options["source_partition"]
        if not synthetic and not task.options.get("source_region_repair"):
            from .source_author import USAGE
            stage_tool(context.work, "source")
            request["regional_builder"] = USAGE
        request["notation_candidates"] = window_notations(plan.get("notation_index", []), request["inventory_region"])
        request["common_source_sections"] = plan["sections"]
        request["regional_source_labels"] = plan["regional_labels"].get(str(request["inventory_region"]["index"]), [])
        request["instructions"] += (
            " Assign the program's section IDs to each statement and proof by their actual source location. "
            "Use the numbered original source in source-index.json and the inventory_region window for ownership. "
            "Start with regional_source_labels to see exact original TeX labels, including equations and their explicit uses in other regions. "
            "For named_proof bind the complete printed argument as proof_source of its labelled target, including across regions. "
            "Use individual steps and shared subresults for local detail. A closing sentence alone is incomplete. "
            "Keep an applicable printed label on each registered mathematical item. Use your own reading to decide the role and coverage of those locations. "
            "Supply an exact source clause for each registered mathematical item, including a single-clause item. "
            "Run source_preflight with your candidate path to check this region. If waiting_for_regions is nonempty, submit your region without waiting. "
            "Inspect routing_advice now, even when waiting_for_regions is nonempty. Check every listed consuming "
            "step. Keep external applications explicit in citation_uses. In allowed_dependencies list local nodes "
            "only, never a bibliographic ID. Preserve the obligation and source of each local check. "
            "If independent_census_preview is present, check the source of the listed possible omissions before returning. Do not wait for the census to finish. "
            "Citation context contains registered premise IDs. If unbound_local_citation_context is present, check that your IDs are registered locally or supplied by a valid cross-region record. "
            "Inspect dependency_cycles now, including all step uses. Separate the parent item and surrounding text "
            "from mathematical prerequisites. Follow the paper and report genuine circularity. "
            "If the join is ready, correct only confirmed mechanical issues owned by your region. The controller will join and check the final registry.")
        if repair := task.options.get("source_region_repair"):
            request["source_region_repair"] = repair
            request["instructions"] += (
                " The current run's earlier region candidate is supplied in source_region_repair. "
                "Supply each listed missing claim from its exact original passage. "
                "Correct invalid_item_fields and clause_diagnostics from the original, including numbering, item kind and local obligations. "
                "Resolve every listed reference_gaps or reference_diagnostics entry using the exact source occurrence and its role. "
                "Use joined_item_problems and joined_reference_problems to repair the listed owned record against the joined source context. "
                "Check every indicated edge against the original. Never drop a genuine use to break a cycle. "
                "For unbound_citation_context, locate the exact available premise records or register the evidenced premises with stable IDs. "
                "Cover the exact additional printed labels or source lines when their mathematical role requires a separate item. "
                "Preserve all compatible records and return the complete region. Explain a source conflict if a requested alias cannot be registered faithfully.")
    else:
        if task.role == "inventory" and not context.config.get("rework"):
            from .inventory_first_pass import notation_index
            request["notation_candidates"] = notation_index(view, source["source_view"])
            from .inventory_assembly import prepare_single_registry
            prepare_single_registry(task, context, request, view, source["cross_reference_candidates"])
        request["instructions"] += (
            " Before returning, run source_preflight with your candidate path appended. "
            "Resolve all listed exact reference occurrences and any other reported mechanical errors.")
    if not context.config["targets"]:
        request["instructions"] += (
            " This is a whole-scope task with an empty targets list. The controller supplies the empty scope_resolution record. "
            "Record the scope's substantive coverage in the assigned source evidence fields.")
        if task.role in {"inventory", "inventory_partition"} and context.config["scope"] == "whole-paper":
            request["instructions"] += (
                " Mark every registered original numbered, prose or inline item as a target. "
                "A fact used by another item still needs its original proof evidence within this whole-paper scope.")
    else:
        request["instructions"] += " Resolve exactly the requested target strings in targets, using their exact spelling."
    if task.role == "independent_inventory":
        request["instructions"] += (
            " Submit the source-first/1 census from candidate-schema.json. Make one section entry for each relevant source section "
            "and explain any exclusions. Give every item its own claim and source. For a compound claim, add every component as a clause. "
            "For a single claim the node claim itself is sufficient. Record triggering risks and substantive proof steps with source pointers. "
            "Give each observed statement, proof and context dependency its own role, local evidence and reason. "
            "Match or exclude each formal candidate by its supplied ID. Record observed citations and cross-references with their mathematical role. "
            "An observation is a mathematical finding. Leave registry-only details such as local Lean certificate IDs to the proposed inventory and graph review. "
            "Inspect source_only_hints from source_preflight when present. Check uncovered cross-referencing prose for "
            "standalone mathematical assertions. For reference_contributions, compare the role to your own "
            "reason in context, including the following derivation. These are questions only. "
            "Check compound_transitions for a substantive inference between "
            "two presentations, beyond the listed equations. Look at outside_observed_statements even if a proof step "
            "already covers the paragraph. For nested_candidates check whether a definition, construction or "
            "corollary within the longer span has its own use and needs a separate observation. Keep a single "
            "observation when these are just steps of the same argument. Add only distinct source-supported items or steps. "
            "These prompts are derived solely from your census and the frozen text.")
    else:
        request["instructions"] += (
            " Before coding the registry, compare notation_candidates (when present) with each formula. "
            "For each compound clause independently list only the local inputs that its precise claim can use. "
            "When a reference names a lemma but imports a separately registered definition or construction "
            "strictly inside that statement, give label_owner as the printed item, resolved_node as the part, "
            "and the exact dependency on that part. Keep the whole lemma as an edge wherever it is used too. "
            "In a source candidate, check=null plus allowed_dependencies=[...] on the clause creates its own "
            "statement_clause check (use [] for none). Alternatively link an explicit check. Compare "
            "clauses_with_all_statement_inputs in first_pass, especially successive arrows, substitutions and "
            "directions. A fact needed for a later proof can be different from a statement input. "
            "In compare_clause_proofs, compare each result against the ORIGINAL derivation of each listed "
            "clause. Its certificate may need an earlier result absent from the type, including in a "
            "proof printed later. Include only individually justified prior results. Never permit "
            "the owner's conclusion or copy the proof inputs as a group. Keep type edges separate. "
            "Check implicit conventions, the ambient object, substitutions and inherited hypotheses, "
            "including use sites outside your region. Inspect first_pass in the same source_preflight. "
            "Compare statement_in_exclusion with excluded prose. Check split_proof_sentence at the word "
            "boundary. For check_separate_proof_passage locate distant inferences in sources with role=proof. "
            "For hypotheses_with_introducing_step distinguish true assumptions from conclusions obtained "
            "at that step. Record an established fact at its origin and link each use. "
            "First examine high_impact assumptions, especially a base object with no statement checks. "
            "Check the ambient model, independent parameters, degenerate cases and proper scope. "
            "For permission_differences, indirect_permissions and same_permissions_across_steps compare the exact claim with "
            "the premises available at that step. Retain only justified permissions for that local proof. "
            "A dependency encapsulated by an earlier result need not be granted again. "
            "These are attention cues only. Neither blanket permissions nor blanket new goals are required. "
            "Cross-check reverse_use_hints against each receiving statement and proof. A location match "
            "alone never justifies an edge. Check unbound_clauses, shared_goals and no_step_goal for "
            "separate certificate obligations, including each independent relation, map and nontrivial reduction. "
            "Start with inferences_to_compare: these steps have no linked certificate. For example, an "
            "equation as a statement_clause may omit the actual substitution or cancellation establishing it. "
            "Check well-definedness, inverse compositions, model changes and the last contradiction even if "
            "the conclusion is already bound. For a required inference certificate use n.local(step_id, "
            "allowed=[...], claim=...) with its exact local inputs. Neither a display nor a final sentence "
            "alone demands a certificate. Do not manufacture extra checks for routine steps. "
            "For no_registered_inputs and origin_not_earlier "
            "identify which earlier steps supply each consumed fact. Use premise.step for the actual introduction "
            "or null for an independently available fact. List the use in proof_steps[].premises. "
            "Compare permissions_to_compare against actual use, without adding artificial premises. "
            " For each actual use of a definition or earlier result, register that premise with its exact "
            "upstream ID and cite that premise at the consuming step. The controller projects this registered use "
            "to the node's proof graph. The same result can also be a statement dependency. Allowed Lean support "
            "is a permission. Use a source-bound premise for a fact the original argument actually invokes.")
        request["instructions"] += (
            " Give every substantive inference an original-step record. Add a separate required Lean goal where "
            "the acceptance specification calls for a certificate, such as a compound clause, nontrivial model "
            "connection, boundary risk or disputed inference. The formalization later maps ordinary valid inferences "
            "to their actual Lean proof fragments. "
            "Use independent_census_preview to examine the indicated clauses, risks and dependency roles. "
            "Start with passage_questions.compare. For each observed risk or inference compare the claim against "
            "nearby_checks, not just the lines. In unpaired_steps check which owner actually proves the claim "
            "and which merely invokes it. Inspect disjoint claims sharing a step, including definition versus "
            "well-definedness and the final inference after a construction. Add a required missing certificate "
            "at the point of inference. A span difference alone never requires an extra goal. Read unmatched_source_locations "
            "to check whether the proposed inventory covers each indicated passage or needs a new source item. "
            "Use proof_context_preview to compare permissions with the exact premises actually used in the written proof. "
            "Register an inference where it is proved and link the enclosing argument through the existing "
            "source dependency. Review shared_proof_passages in preflight and keep a separate use only when "
            "it has its own mathematical application or context. "
            "Resolve differences against the manuscript before submitting. These are advisory checks; mathematical approval needs an independent review.")
        if context.config.get("early_citation_sources"):
            request["instructions"] += (
                " For a genuinely background reference, register the manuscript's exact citation, its asserted role "
                "and the best locator visible in the source. The documentary worker checks the preferred accessible edition. "
                "Consult the primary result during graph work whenever you need it to establish the role, mathematical "
                "assumptions, or content of an operative reference.")
    if not rework_basis:
        request["instructions"] += (
            " Read the entire assigned manuscript or multi-passage region in this session. "
            "Plan all proof obligations together before submission. Literal proof_windows where supplied "
            "are navigation hints only. Include arguments outside them. In each argument check the general "
            "rule AND its actual instantiation, introduced hypotheses, witnesses, inverse maps, both "
            "inclusions, quotient reductions and intermediate isomorphisms used by the source. "
            "Give one registry entry per distinct inference, with all of its consumers. "
            "Batch the preflight across the assignment. Do not launch a separate reader per paragraph.")
    if rework_basis:
        request["inventory_rework_basis"] = {key: value for key, value in rework_basis.items() if key != "data"}
        hint = context.work / "registry-retry-hint.json"
        if hint.is_file():
            request["earlier_partial_proposal"] = hint.name
            request["instructions"] += (
                " For a self-return inspect earlier_partial_proposal. Its delta contains compatible "
                "drafts on this exact base. For kind=returned_inventory start with the delta, which already "
                "round-tripped through the current source preflight. Retain sound edits by row instead of "
                "reconstructing them. The open finding IDs are obligations, not evidence of failure or success. "
                "Check each proposal against the manuscript, finish outstanding changes, run preflight and "
                "submit the complete combined delta. Never rely on the draft as a review or approval.")
        request["instructions"] += (
            " For localized rework, use the candidate-schema edit form. Copy base_sha256 from inventory_rework_basis, "
            "then replace or remove a row by its 1-based index in the indicated record collection. "
            "Use a null row index to append an explicit record and a null record to remove a named row. "
            "Indices always refer to the original order, so other edits do not shift them. "
            "The controller preserves every unedited field and validates the whole new inventory.")
    preview = context.work / "registry-edit-preview.json"
    if preview.is_file():
        request["registry_edit_preview"] = preview.name
        request["instructions"] += (
            " The program checked compatible structured edits in registry_edit_preview. The edit form starts "
            "from its candidate record and exact hash. Address the remaining findings using the original source. "
            "Independent review of the new source graph remains required.")
        pending = context.work / registry_edits.PENDING_EDITS
        if pending.is_file():
            request["registry_pending_edits"] = pending.name
            request["instructions"] += (
                " Start with registry_pending_edits. It contains each unresolved independent finding with its original passage, "
                "program diagnostic, conflicting proposals and the current local records. Read each shared_edit_sites "
                "group together. Apply a common correction once, address each distinct concern and keep conflicting "
                "claims separate. Inspect the original passage "
                "and edit only the necessary records on the exact candidate hash. Preserve the operations already "
                "applied to open findings. Whole-paper and section coverage will be judged again in graph review.")


def inventory_tools(request, task, context, *, local_edit, rework_basis):
    if task.role == "inventory":
        from .lean_registry import FILE as registry_file, GUIDE as registry_guide
        if local_edit and "lean_registry" in local_edit[1]:
            write_json(context.work / registry_file, local_edit[1]["lean_registry"])
        if (context.work / registry_file).is_file():
            request["lean_registry"] = registry_file
            request["instructions"] += "\n" + registry_guide
        routed = next((scope for event in reversed(context.config.get("rework",[]))
                       if (scope := (event.get("review") or {}).get("source_census_recheck"))), None)
        if routed and routed.get("reference_targets"):
            request["independently_routed_references"] = routed["reference_targets"]
            request["instructions"] += (
                " A separate reader was assigned the listed census references. Resolve all disputed uses in "
                "your own registry against the source. Keep each proof span intact and record each actual "
                "attribution. Do not edit the independent census. If your side is complete, report that explicitly "
                "and explain remaining disagreements. Unresolved registry issues must still be returned.")
    if not local_edit and task.role == "inventory" and (context.work / "registry-join.json").is_file():
        request["local_returns"] = "registry-join.json"
        receipt = load_json(context.work / "registry-join.json")
        if questions := receipt.get("questions"):
            delta = load_json(context.work / "registry-questions-delta.json")
            require(rework_basis and delta["base_sha256"] == rework_basis["sha256"]
                    and digest(delta) == questions["delta_sha256"] and questions["approval"] is False
                    and questions["proposal_only"] is True and questions["open_questions"],
                    "The unaccepted registry proposal changed.")
            request["unresolved_template"] = "registry-questions-delta.json"
            request["instructions"] += (
                " Inspect questions.open_questions in registry-join.json. The unresolved_template is a structurally "
                "checked but unaccepted draft against inventory_rework_basis, including unfinished local proposals. "
                "Resolve each objection against the manuscript yourself. Adopt or revise each edit explicitly. "
                "Recheck every related owner and source span, then run source_preflight on your own complete submission. "
                "Never clear an unresolved objection solely because an edit passed structural validation.")
        elif recovered := receipt.get("recovery"):
            delta = load_json(context.work / "registry-recovery-delta.json")
            require(rework_basis and delta["base_sha256"] == rework_basis["sha256"]
                    and digest(delta) == recovered["delta_sha256"], "Reconciliation proposal changed.")
            request["partial_join_template"] = "registry-recovery-delta.json"
            request["instructions"] += (
                " Start with partial_join_template, an editable delta relative to inventory_rework_basis. "
                "The controller already validated the compatible groups together. Preserve them, "
                "resolve unresolved_groups and verify the combined scope. All groups still require review.")
        request["instructions"] += (
            " Read registry-join.json for the join failure and local-edit-*/response.json for individual "
            "proposals. Retain compatible edits, reconcile unresolved changes against the manuscript "
            "and return a complete candidate or a delta against inventory_rework_basis.")


def registry_policy(request, task, context, *, local_edit, rework_basis, synthetic):
    if task.role in {"inventory", "inventory_partition"} and request.get("source_preflight"):
        if not synthetic and context.config.get("fresh_manuscript") and not local_edit:
            request["require_input_uses"] = True
            request["require_clause_roles"] = True
            if task.role == "inventory":
                from . import step_disposition
                request["changed_inference_review"] = True
                request["instructions"] += step_disposition.INSTRUCTIONS
            request["instructions"] += (
                " On first reading give every clause type_inputs (statement) and roles "
                "{definition,background,check_only,via}. Each via entry is {target,provider}. "
                "Use state(...,uses=...,defines=...,background=...,local=...,via=[(target,provider)],allowed=...). "
                "Distinguish body, quantified conditions, proof premises, reading context and check-only aids. "
                "Never infer use from permission. Statement edges must be exactly the union of types and bodies. "
                "Bind each context edge to its clause and each proof edge to its actual consuming premise.")
            request["instructions"] += (
                " Each proof step with premises and a local check needs input_uses. For every consumed premise "
                "record {premise,subject,purpose,goals,direct,through}. Use exact local goal IDs. "
                "direct lists requested Lean dependencies from that premise, through lists explicitly used "
                "one-hop inputs of its definition or prior result. Both may be empty. Do not widen permissions.")
        request["instructions"] += (
            " Audit all proof steps as one batch on the first pass. A statement_clause checks a "
            "formula, not the derivation. Bind substantive transitions or justify shared coverage. "
            " Record each mathematical assertion and inference on the first reading. Use state and reason with "
            "consume for each input. Inspect use_coverage and r.uses_of(report, target=...) for shared objects "
            "when the source builder is available. Review argument_index.focus by owner in source-arguments.json "
            "after successful preflight. Inspect r.roles(report,owner) and r.role_questions(report) first, "
            "then r.object_questions(report,exclude_roles=True) for the other issues. Follow each with "
            "r.trace_inputs(report,owner,step). Distinguish actual premises, indirect paths, "
            "statement inputs and local permissions. Inspect weaker alternatives on demand. "
            "For rework start with changes_only=True. Every open finding still needs resolution. "
            "These cues do not justify adding or deleting an edge. Separate independent outputs. "
            "When present inspect independent_census_preview.author_sites. A shortage compares only co-located "
            "checks, so verify the owner, distinct outputs, references and any remote evidence yourself. "
            "Before submitting, inspect first_pass.consumer_questions by consuming step. Distinguish use, "
            "specialization and actual construction in the producer's proof. If only its statement is needed, "
            "do not invent another edge. ")
        if context.config.get("source_mode") == "tex":
            request["instructions"] += (
                "Only the frozen TeX is authoritative. Bind complete original spans including separated proofs. "
                "Do not spend time locating pages in a reading copy. Run the batch preflight after all edits.")
        else:
            request["instructions"] += (
            "Inspect incomplete_pdf_ranges even with a valid start pointer. "
            "Read pdf_reading_queue in source_preflight before submitting. For each missing start pointer, "
            "inspect the actual rendered PDF, including continuations and cross-page clauses. Page hints are "
            "only navigation aids. Record a confirmed physical first page per listed node and part with "
            "Registry.locate or the corresponding candidate field. If uncertain, leave it unset and explain. "
            "Repeat preflight once after the batch. Never shorten the original passage to obtain a match.")
