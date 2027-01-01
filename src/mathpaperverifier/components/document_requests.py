"""Attach citation evidence, edition choices and prior-work instructions."""
from .worker_tools import attempt_command
from ..core.contracts import write_json
from ..core.policy import data


def citation_inputs(request, task, context, *, background_packet, synthetic):
    if background_packet:
        from .citation_sources import PARTIAL_PACKET
        request["incorporated_background_citations"] = [row["id"] for row in background_packet["uses"]]
        request["early_primary_documents"] = PARTIAL_PACKET
        request["instructions"] += (
            "\nThe candidate template includes primary-source evidence already collected for these exact background citations. "
            "Leave those entries and files intact. Read operative_documents in the handoff for the already located primary results. "
            "Use their document paths where relevant and independently establish applicability and all operative Lean certificates. "
            "Report any substantive disagreement with a carried citation for rework. All uses still receive independent final review.")
        if scope := background_packet.get("return_scope"):
            request["returned_citations"] = scope["reopen"]
            request["instructions"] += (
                " Focus the return on returned_citations. Recheck the precise cited edition, theorem and proof "
                "pinpoint in the selected edition. Identify any unsupported attribution separately "
                "from the validity of the mathematical inference. Preserve all other recorded uses and the checked project.")
    if task.role == "citations" and not synthetic:
        from ..core.obligations import citation_checklist

        checked = data(context.inputs, "proof_checks")["local_bindings"]
        checklist = citation_checklist(data(context.inputs, "inventory"), checked)
        if checklist:
            request["operative_citation_checklist"] = "operative-citation-checklist.json"
            write_json(context.work / request["operative_citation_checklist"], checklist)
            request["instructions"] += (
                "\nFor every operative use, open operative_citation_checklist. Copy each exact premise id into its certificate "
                "and use the listed frozen Lean goal for it and for the conclusion bridge. Context ids describe facts available "
                "in the manuscript. They are separate from the cited result's premise ids. If an approved goal is mathematically "
                "unsuitable, give its exact source and request the corresponding rework. Run lean_candidate_preflight to check the binding. "
                "When the new provenance proofs use the checked manuscript without changing it, place them in a separate "
                "PaperOrder/Citations module that imports the necessary checked sections. Add the citation module to the build and "
                "candidate modules. Keep earlier proof modules unchanged; request upstream rework if an earlier argument must change.")


def primary_sources(request, task, context, *, synthetic):
    if task.role in {"citation_sources","citations"} and not synthetic:
        request["instructions"] += (
            " Archive a work once. Reuse identical file bytes across its locators. Fill edition_access for each occurrence. Set published=available/unavailable/not_published, "
            "preprint=available/unavailable/not_consulted, selected=published/preprint/unavailable, "
            "note=actual access attempts, identifiers and limits. Put the exact edition read and locator "
            "in source_locator. Mark limited records explicitly as 'abstract only' or 'metadata only'. "
            "If both texts are inaccessible set source_status=unavailable, put the sought "
            "locator in source_locator, and save note verbatim in citation-sources/<key>.access.txt as "
            "source_file. Complete the documentary assignment with that record, without asking for rework. "
            "For a proof use keep all Lean checks and formalize the required mathematics independently.")
    if task.role in {"citation_sources", "citations", "literature"} and not synthetic:
        from .literature_revision import prior_documents, stage_primary_documents

        reopened = request.get("returned_citations", ())
        documents = [] if task.role == "citation_sources" else stage_primary_documents(
            context, search=task.role == "literature", reopened=reopened)
        if task.role != "literature":
            covered = {key for row in documents for key in row["citation_keys"]}
            documents.extend(prior_documents(context, reopened=reopened, covered=covered))
        if documents:
            write_json(context.work / "source-documents.json", documents)
            request["available_source_documents"] = "source-documents.json"
            request["instructions"] += (
                "\nConsult the indexed local files before downloading. Verify the preferred edition and exact passages "
                "for your assigned uses or contributions. Establish dates, applicability and any Lean bridge independently. "
                "Seek additional primary sources where needed.")
        if (context.work / "source-access-limits.json").is_file():
            request["source_access_limits"] = "source-access-limits.json"
            request["instructions"] += (
                " Reuse source_access_limits to avoid repeating failed lookups. These are access records only. "
                "Do not cite them as primary texts or proof evidence.")
    if task.role == "literature" and not synthetic:
        if (context.work / "search-leads.json").is_file():
            request["search_leads"] = "search-leads.json"
            request["instructions"] += (
                "\nUse available search leads and archived originals for unchanged claims. Check sources, dates, scope, "
                "proofs and coverage independently. Complete any missing searches and the full historical comparison. "
                "The acquisition worker supplies no judgment.")
        command = attempt_command(context, "preflight-literature")
        request["literature_preflight"] = {"command": command, "append": "candidate JSON path relative to your working directory"}
        from .literature_revision import prepare_literature_revision

        if task.options.get("provisional_history"):
            request["instructions"] += (
                "\nThis is a same-run first pass on the original paper. Graph review is still open. "
                "Prepare the actual searches, closest primary works and bounded assessments in the normal "
                "literature schema. Verify the historical arguments now. The formal literature author will "
                "reconcile these records with the frozen registry. This draft has no acceptance status.")
        elif archive := prepare_literature_revision(context):
            request["prior_literature_archive"] = archive
            request["instructions"] += (
                "\nThe previous same-version literature candidate and its original-source files were staged and hash-checked. "
                "When available, start with history-worklist.json. It links the exact previous adverse checks and findings "
                "to targets. same_record N is record N starting at one. Inspect also_read and the scope of every finding. "
                "historical-return-scope.json is the expanded list of targets. Check assigned-objections.json if present. "
                "Inspect the preflight changes and unchanged targets, including the effect of unchanged prior records. "
                "Explain any disagreement rather than editing evidence for a superficial difference. "
                "Use the listed claim, source edition, theorem, premises and individual citation sites to address "
                "each issue. A shared document alone does not establish applicability. "
                "Start from that candidate when resolving the listed independent findings. Preserve applicable searches, "
                "primary documents and unaffected contribution records. Extend the assessment when a changed source affects other claims. "
                "The new submission must still satisfy the full literature contract.")
        else:
            from .literature_draft import stage_dossier, stage_rebased_search
            note = (stage_dossier(context) if "literature_draft" in context.inputs
                    else stage_rebased_search(context))
            if note:
                request["provisional_literature"] = note
                request["instructions"] += (
                    "\nUse the same-run search dossier as editable research material. Inspect the current graph, "
                    "changed items, original claims and open problem coverage. If present, read history-attention.json "
                    "for prior objections. Account for additions, removals, and changes in scope. "
                    "Reconcile every claim, reference, "
                    "historical argument and date with the exact paper and primary evidence. Do not repeat a "
                    "completed query without a reason. Extend or correct searches as needed. The controller "
                    "inherits no judgment. Submit and preflight the complete current candidate.")
        request["instructions"] += (
            "\nArchive each cited primary document or the exact supporting excerpt with its source metadata in your work directory. "
            "Use the resulting relative path for each date_source, statement_source, proof_source, and problem source file. "
            "Check each claimed comparison against the printed proof, including its case splits, hypotheses "
            "and formulas. If you find a defect, identify the printed step, its effect, the extent of any "
            "independent repair and the precise claim still justified. Check other uses of the same source. "
            "A substitute proof cannot certify the printed argument. "
            "Keep public URLs in the appropriate URL fields. For unavailable documents record the missing evidence and its limits. "
            "Run literature_preflight with your candidate path before returning. Address all errors together. "
            "Check shared_evidence and related_items_to_check and review each entry in acceptance_blockers against the actual source. "
            "Record unresolved questions honestly even when the candidate is ready for independent review.")


def document_policy(request, task, context, *, final_part):
    if task.role == "literature" or final_part == "literature":
        if context.config.get("novelty_mode") == "research":
            request["novelty_mode"] = "research"
            request["instructions"] += (
                " Use bounded public research. Report qualitative overlap, possible_extension, "
                "possible_corollary, partial_overlap or different_proof with exact priors, reason and limits, "
                "comparison=null and comparisons=[] as appropriate. These are assessments, not formal implications. "
                "No historical Lean kit is requested. Do not claim reduction or strict_extension without one. "
                "Keep exact source checks for all uses, dates, claims and problem coverage. "
                "In review verify supplied evidence first and search again only for material gaps.")
        request["instructions"] += (
            " Separate priority, correctness of the printed proof, and effect on the current claim. "
            "On each search, list claims only if it is scoped to those IDs. Omission means all claims. "
            "For a limited or missing historical proof, record impact with limitation, reason, priority "
            "and correctness. Assess the two effects independently as material, unaffected or unresolved. "
            "Check the reasoning for any unaffected classification against the exact cited locations. "
            "A same-result claim always requires a matched source statement and reviewed printed proof. "
            "For a potentially equivalent result compare all hypotheses and conclusions and inspect "
            "the original proof. Follow earlier references to the extent needed to settle an assigned "
            "comparison or a premise actually used here. Record unrelated historical gaps and their "
            "limits without starting a recursive audit of all earlier publications. A material gap "
            "or unsupported mathematical claim stays unresolved. Give one exact locator and the effect "
            "for each objection, using stable claim and prior IDs. Do not add marginal references "
            "to answer a specific objection. Never convert an unresolved use into a background citation.")
    if task.role in {"literature", "citations", "citation_sources", "final_review", "graph_review", "inventory", "inventory_partition"}:
        request["instructions"] += (
            " Prefer the accessible published full text. Otherwise use the corresponding accessible preprint "
            "alone and label its edition and locator. Never transfer numbering to an unseen edition. "
            "Do not request a second version, a bibliography edit or a retry solely for edition availability. "
            "Reuse recorded lookups. Distinguish a known mathematical discrepancy from an access limitation.")
    if task.role == "final_review":
        request["instructions"] += (
            " If edition_access.selected is unavailable, independently check the access log and record "
            "citation_source as not_applicable with an explicit reason. This skips only the documentary check. "
            "Always judge citation. For available texts judge citation_source as consistent or valid when confirmed. "
            "Only background uses may omit premises or consequence by explicitly marking them not_applicable. "
            "Bind each adverse source judgment to a citation finding with scope=source, use, node and source span. "
            "For adverse operative applications use scope=citation and the exact premise or conclusion certificate. "
            "An accurately disclosed access limit is not a finding "
            "requiring rework. Never approve a claim about the contents of an unread paper.")
    if task.role == "literature" or final_part == "literature":
        request["instructions"] += (
            " Put inaccessible leads in dated searches and claim limits. Assess only the accessible search "
            "scope and explicitly limit priority claims. Do not promote an inaccessible lead to a verified prior "
            "or restart a search with no new materials. Record known unresolved mathematical conflicts separately.")
