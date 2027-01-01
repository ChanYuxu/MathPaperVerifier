"""Versioned candidate contracts; free mathematical prose lives in named fields."""
from .contracts import ContractError, require
from .schema_fields import (
    DAY_PATTERN, DOCUMENT, DOCUMENT_PATH, NULL_TEXT, PAIR, PUBLICATION_DATE, PUBLICATION_PATTERN,
    SEARCH_DATE, SPAN, STRINGS, TEXT, arr, obj,
)


NODE = obj({"id": TEXT, "kind": {"enum": ["definition", "construction", "lemma", "proposition", "theorem", "corollary", "claim"]},
            "label": TEXT, "main_result": {"type": "boolean"}, "source": SPAN,
            "statement_dependencies": STRINGS, "proof_dependencies": STRINGS,
            "proof_steps": arr(obj({"id": TEXT, "source": SPAN, "claim": TEXT, "premises": STRINGS})),
            "required_checks": arr(obj({"id": TEXT, "kind": {"enum": ["statement_clause", "construction", "model_bridge", "representative_instance", "proof_step"]},
                                        "claim": TEXT, "source": SPAN}))})
# Optional for legacy inventories. The list is complete for its own inference
# or absent. A local use cannot authorize a dependency of its parent theorem.
NODE["properties"]["proof_steps"]["items"]["properties"]["input_uses"] = arr(obj({
    "premise": TEXT, "subject": TEXT, "purpose": TEXT, "goals": STRINGS, "direct": STRINGS, "through": STRINGS,
}))
USE = obj({"id": TEXT, "node": TEXT, "source": SPAN, "bibliographic_source": TEXT,
           "result": TEXT, "premises": STRINGS, "role": {"enum": ["proof", "background"]}})
INVENTORY = obj({"nodes": arr(NODE), "citation_uses": arr(USE),
                 "contributions": arr(obj({"id": TEXT, "nodes": STRINGS, "claim": TEXT, "source": SPAN})),
                 "excluded": arr(obj({"source": SPAN, "reason": TEXT}))})
MAPPING = obj({"node": TEXT, "statement": TEXT, "proof": NULL_TEXT,
               "construction": NULL_TEXT,
               "status": {"enum": ["defined", "proved", "refuted", "conditional", "pending"]},
               "conditional_goal": NULL_TEXT, "conditional_proof": NULL_TEXT, "conditional_parameters": STRINGS,
               "file": TEXT, "start_line": {"type": "integer", "minimum": 1}, "end_line": {"type": "integer", "minimum": 1}})
PROJECT = obj({"project": TEXT, "modules": STRINGS, "mappings": arr(MAPPING),
               "local_checks": arr(PAIR),
               "proof_steps": arr(obj({"node": TEXT, "step": TEXT, "file": TEXT,
                                       "start_line": {"type": "integer", "minimum": 1},
                                       "end_line": {"type": "integer", "minimum": 1}, "declarations": STRINGS, "explanation": TEXT}))})
REVIEW = obj({"verdict": {"enum": ["passed", "needs_revision", "blocked", "completed_with_findings"]},
              "matches": arr(obj({"observed": TEXT, "node": NULL_TEXT, "checks": STRINGS, "reason": TEXT})),
              "checks": arr(obj({"item": TEXT, "aspect": TEXT,
                                  "decision": {"enum": ["consistent", "valid", "minor_completion", "different", "alternative", "gap", "invalid", "unresolved", "not_applicable"]},
                                  "reason": TEXT})),
              "findings": arr(obj({"id": TEXT, "node": TEXT,
                                    "kind": {"enum": ["inventory", "statement", "proof", "citation", "literature"]},
                                    "claim": TEXT, "certificate": NULL_TEXT})),
              "reason": TEXT})
BACKTRANSLATION = obj({"translations": arr(obj({"node": TEXT, "statement": TEXT, "natural_language": TEXT})),
                       "local_translations": arr(obj({"id": TEXT, "goal": TEXT, "natural_language": TEXT}))})
CITATIONS = obj({**PROJECT["properties"], "uses": arr(obj({"id": TEXT,
                 "decision": {"enum": ["applicable", "not_applicable", "unresolved", "background"]},
                 "source_file": TEXT, "result_declaration": NULL_TEXT, "premises": arr(PAIR),
                 "conclusion": {"anyOf": [PAIR, {"type": "null"}]}, "reason": TEXT}))})
HISTORY = obj({"id": TEXT, "project": TEXT, "prior_modules": STRINGS, "comparison_modules": STRINGS,
               "background_modules": STRINGS, "target_claim": TEXT, "target_source": SPAN,
               "prior_source": DOCUMENT, "proof_source": DOCUMENT, "publication_source": DOCUMENT, "publication_date": PUBLICATION_DATE,
               "prior_declaration": TEXT, "allowed_background": STRINGS, "bridge": PAIR,
               "separation": {"anyOf": [PAIR, {"type": "null"}]}})
LITERATURE = obj({"searches": arr(obj({"date": SEARCH_DATE, "source": TEXT, "query": TEXT, "url": TEXT})),
                  "claims": arr(obj({"id": TEXT, "decision": {"enum": ["not_found", "prior_result", "possible_extension", "possible_corollary", "partial_overlap", "different_proof", "reduction", "strict_extension", "unresolved", "outside_scope"]},
                                     "reason": TEXT, "limits": TEXT, "comparison": NULL_TEXT})),
                  "comparisons": arr(HISTORY)})
SCHEMAS = {"reader_assistant": obj({"answer": TEXT, "note": NULL_TEXT, "sources": arr(obj({"node": NULL_TEXT, "label": TEXT}))}), "inventory": INVENTORY, "independent_inventory": INVENTORY, "statements": PROJECT,
           "support_draft": obj({"files": arr(TEXT), "guide": TEXT}),
           "proofs": PROJECT, "citations": CITATIONS, "literature": LITERATURE,
           "backtranslation": BACKTRANSLATION, "graph_review": REVIEW,
           "statement_review": REVIEW, "proof_review": REVIEW, "final_review": REVIEW}
SCHEMAS["working_statement_review"] = obj({
    "module": TEXT, "source_sha256": TEXT,
    "observations": arr(obj({"declaration": TEXT, "source": SPAN,
                             "assessment": {"enum": ["consistent", "different", "uncertain"]}, "reason": TEXT}))})
SCHEMAS["primary_draft"] = SCHEMAS["support_draft"]
SCHEMAS["core_proof"] = obj({"basis_sha256": TEXT, "guide": TEXT})
SCHEMAS["evidence_draft"] = obj({"basis_sha256": TEXT, "guide": TEXT, "index": {"type": "object"}})
SCHEMAS["evidence_draft"]["properties"]["ready_for_checks"] = obj({"nodes":STRINGS,"reason":TEXT})
SCHEMAS["interface_draft"] = SCHEMAS["support_draft"]
SCHEMAS["working_draft"] = SCHEMAS["support_draft"]
RESPONSE = obj({"outcome": {"type": "string", "enum": ["complete", "needs_revision", "blocked"]},
                "payload_path": NULL_TEXT, "reason": TEXT,
                "rework_category": {"type": ["string", "null"], "enum": [None, "inventory", "statement", "proof", "citation", "literature"]}})

# The manuscript-specific records remain in their own module so the component
# protocol does not depend on one formalizer or one review implementation.
from .manuscript import PREMISE, PREMISE_SUPPORT, install
install(SCHEMAS)
SCHEMAS["inventory_partition"] = SCHEMAS["inventory"]
SCHEMAS["written_proof_review"] = obj({"checks": REVIEW["properties"]["checks"], "reason": TEXT})
SCHEMAS["graph_review"]["properties"]["research_notes"] = arr(obj({
    "item": TEXT, "aspect": TEXT, "suggestion": TEXT, "outside_scope": TEXT}))
_graph_finding = SCHEMAS["graph_review"]["properties"]["findings"]["items"]
_graph_finding["properties"]["pdf_locator_parts"] = {"type": "array", "minItems": 1, "uniqueItems": True,
                                                     "items": {"enum": ["statement", "proof"]}}
_graph_finding["properties"]["pdf_locator_ranges"] = {**arr(obj({
    "part": {"enum": ["statement", "proof"]}, "file": TEXT,
    "start_page": {"type": "integer", "minimum": 1}, "end_page": {"type": "integer", "minimum": 1},
})), "minItems": 1, "maxItems": 2}
_graph_finding["properties"]["registry_edits"] = arr({"anyOf": [
    obj({"operation": {"const": "add_dependency"}, "target": TEXT,
         "role": {"enum": ["statement", "proof", "context"]}}),
    obj({"operation": {"const": "remove_dependency"}, "target": TEXT,
         "role": {"enum": ["statement", "proof", "context"]}}),
    obj({"operation": {"const": "attach_premise"}, "step": TEXT, "premise": TEXT}),
    obj({"operation": {"const": "register_premise"}, "step": TEXT, "premise": PREMISE}),
    obj({"operation": {"const": "detach_premise"}, "step": TEXT, "premise": TEXT}),
    obj({"operation": {"const": "rebind_premise"}, "premise": TEXT, "previous_source": SPAN, "claim": TEXT, "source": SPAN}),
    obj({"operation": {"const": "add_premise_support"}, "premise": TEXT, "previous_source": SPAN, "support": PREMISE_SUPPORT}),
    obj({"operation": {"const": "register_check"}, "id": TEXT,
         "kind": SCHEMAS["inventory"]["properties"]["nodes"]["items"]["properties"]["required_checks"]["items"]["properties"]["kind"],
         "claim": TEXT, "step": NULL_TEXT, "allowed_dependencies": STRINGS}),
    obj({"operation": {"const": "bind_clause_check"}, "clause": TEXT, "id": TEXT}),
    obj({"operation": {"const": "correct_check_claim"}, "id": TEXT, "previous_claim": TEXT, "claim": TEXT}),
    obj({"operation": {"const": "extend_check_dependencies"}, "id": TEXT, "previous_dependencies": STRINGS,
         "add": STRINGS}),
    obj({"operation": {"const": "remove_check_dependencies"}, "id": TEXT, "previous_dependencies": STRINGS,
         "remove": STRINGS}),
    obj({"operation": {"const": "reclassify_cross_reference"}, "command": TEXT, "target": TEXT, "resolved_node": TEXT,
         "previous_role": {"enum": ["statement", "proof", "background"]},
         "role": {"enum": ["statement", "proof", "background"]}, "reason": TEXT}),
]})
SCHEMAS["citation_sources"] = obj({
    "uses": SCHEMAS["citations"]["properties"]["uses"],
    "search_leads": arr(obj({"claim": TEXT, "search": LITERATURE["properties"]["searches"]["items"],
                             "locator": TEXT, "document": NULL_TEXT}))}, required=["uses"])
from .census import schema as census_schema
SOURCE_CENSUS = census_schema(SCHEMAS["inventory"]["properties"]["nodes"]["items"])
SCHEMAS["independent_inventory"] = {"anyOf": [SOURCE_CENSUS, SCHEMAS["independent_inventory"]]}


def validate_research_notes(payload):
    """Optional ideas attach to positive decisions and never supply a missing review."""
    notes = payload.get("research_notes", [])
    if not notes:
        return
    checked = {(row["item"], row["aspect"]): row["decision"] for row in payload["checks"]}
    seen = set()
    for note in notes:
        key = note["item"], note["aspect"]
        require(checked.get(key) in {"consistent", "valid"},
                "An optional research note needs its own positively reviewed item and aspect.")
        text = note["suggestion"].strip()
        require(text and note["outside_scope"].strip() and (*key, text) not in seen,
                "Give a distinct research suggestion and explain why it lies outside the paper's obligations.")
        seen.add((*key, text))


def validate(value, schema):
    try:
        from jsonschema import Draft202012Validator
    except ImportError as error:
        raise ContractError("Install this repository's dependencies with .venv/bin/pip install -e .") from error
    errors = sorted(Draft202012Validator(schema).iter_errors(value), key=lambda item: str(item.path))
    if errors:
        from .schema_diagnostics import explain
        raise ContractError(explain(errors))
