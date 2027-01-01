"""Manuscript contracts. These records describe evidence, not an Agent's verdict."""
from .schema_fields import DOCUMENT, TEXT, NULL_TEXT, PUBLICATION_DATE, SPAN, STRINGS, PAIR, arr, obj

ORIGINAL = ["valid", "routine_omission", "local_error", "substantive_gap", "invalid", "not_expanded", "unresolved"]
ROUTES = ["faithful", "conventional_completion", "local_repair", "substantive_completion", "alternative", "unavailable", "unresolved"]
REPAIRS = ["routine_completion", "local_repair", "substantive_completion", "alternative_proof", "statement_revision", "translation_repair"]
BOOL = {"type": "boolean"}
MAYBE_SPAN = {"anyOf": [SPAN, {"type": "null"}]}
PDF_LOCATION = {"anyOf": [obj({"file": TEXT, "page": {"type": "integer", "minimum": 1},
                              "box": {"anyOf": [arr({"type": "number"}), {"type": "null"}]}}), {"type": "null"}]}

NODE_FIELDS = {
    "origin": {"enum": ["numbered", "prose", "inline", "external", "support"]},
    "printed_number": NULL_TEXT, "tex_label": NULL_TEXT, "supplement_number": NULL_TEXT,
    "ordinal": {"type": "integer", "minimum": 1}, "section": TEXT,
    "proof_section": NULL_TEXT, "scope_role": {"enum": ["target", "prerequisite"]},
    "parent_item": NULL_TEXT,
    "sources": arr(obj({"role": {"enum": ["introduction", "condition", "use", "proof", "context"]}, "span": SPAN})),
    "proof_source": MAYBE_SPAN, "pdf_location": PDF_LOCATION, "proof_pdf_location": PDF_LOCATION,
    "context_dependencies": STRINGS,
    "clauses": arr(obj({"id": TEXT, "claim": TEXT, "source": SPAN, "check": NULL_TEXT})),
    "risks": arr(obj({"id": TEXT, "kind": {"enum": ["vacuity", "boundary", "model", "construction", "translation"]},
                      "source": SPAN, "claim": TEXT, "checks": STRINGS})),
}

# Optional in legacy registries. A declared clause input must be an actual
# statement edge. Local Lean permissions are validated separately.
NODE_FIELDS["clauses"]["items"]["properties"]["type_inputs"] = STRINGS
# Legacy clauses may have neither property or just type_inputs. Fresh drafts
# carry both, even for a clause that is independent of any earlier object.
NODE_FIELDS["clauses"]["items"]["properties"]["roles"] = obj({
    "definition":STRINGS, "background":STRINGS, "check_only":STRINGS,
    "via":arr(obj({"target":TEXT,"provider":TEXT})),
})

MATERIAL = obj({"id": TEXT, "description": TEXT, "source": MAYBE_SPAN, "nodes": STRINGS,
                "dimensions": arr({"enum": ["statement", "proof", "citation", "contribution"]}),
                "status": {"enum": ["missing", "ambiguous", "available"]}, "reason": TEXT})
EXTERNAL = obj({"id": TEXT, "bibliographic_key": TEXT, "title": TEXT, "url": TEXT, "version": TEXT,
                "locator": TEXT, "statement": TEXT, "source": MAYBE_SPAN,
                "correction": NULL_TEXT})
PREMISE_SUPPORT = obj({"source": SPAN, "role": {"enum": ["definition", "earlier_result", "specialization", "assumption"]},
                       "reason": TEXT})
PREMISE_SUPPORT["properties"]["producer"] = obj({"node": TEXT, "step": TEXT})
PREMISE = obj({"id": TEXT, "node": TEXT, "step": NULL_TEXT, "claim": TEXT, "source": SPAN,
               "kind": {"enum": ["hypothesis", "definition", "earlier_result", "external", "unproved"]},
               "dependencies": STRINGS})
PREMISE["properties"]["supporting_sources"] = arr(PREMISE_SUPPORT)
REFERENCE = obj({"node": TEXT, "source": SPAN, "command": TEXT, "target": TEXT,
                 "role": {"enum": ["statement", "proof", "background"]}, "resolved_node": NULL_TEXT, "use": NULL_TEXT, "reason": TEXT})
REFERENCE["properties"].update(local_step=TEXT, local_premise=TEXT, label_owner=TEXT)
CONTEXT = obj({"id": TEXT, "premises": arr(obj({"id": TEXT,
              "mode": {"enum": ["original_hypothesis", "established", "open"]},
              "certificate": {"anyOf": [PAIR, {"type": "null"}]}}))})
USE_FIELDS = {"external": TEXT, "step": NULL_TEXT, "direction": TEXT, "context": STRINGS,
              "transition": {"enum": ["direct", "nontrivial", "unresolved"]}}

REPAIR = obj({"id": TEXT, "node": TEXT, "kind": {"enum": REPAIRS}, "step": NULL_TEXT,
              "original_source": SPAN, "revised_source": SPAN, "reason": TEXT,
              "original_goal": TEXT, "revised_goal": TEXT, "revised_proof": TEXT,
              "original_certificate": NULL_TEXT, "added_lemmas": STRINGS,
              "steps": STRINGS, "affected_nodes": STRINGS, "allowed_dependencies": STRINGS,
              "translation_before": {"anyOf": [obj({"version": {"enum": ["baseline", "current_run"]}, "record": TEXT,
                  "node": TEXT, "part": {"enum": ["statement", "proof"]}, "declaration": TEXT, "source": SPAN}), {"type": "null"}]}})
ASSESSMENT = obj({"node": TEXT, "original_proof": {"enum": ORIGINAL}, "route": {"enum": ROUTES},
                  "reason": TEXT})
REPAIR_REVIEW = obj({"id": TEXT, "classification": {"enum": REPAIRS}, "same_statement": BOOL,
                     "same_core_method": BOOL, "no_added_assumptions": BOOL,
                     "coverage_complete": BOOL, "resolved": BOOL, "reason": TEXT})
FINDING_FIELDS = {"scope": {"enum": ["statement", "component", "proof_step", "citation", "contribution", "source", "translation"]},
                  "component": NULL_TEXT,
                  "step": NULL_TEXT, "use": NULL_TEXT, "contribution": NULL_TEXT, "source": MAYBE_SPAN}
REVISION_DECISION = obj({"node": TEXT, "dimension": {"enum": ["statement", "proof", "citation", "contribution"]},
                         "decision": {"enum": ["reviewed", "unchanged", "needs_revision", "unresolved"]},
                         "reason": TEXT})
PRIOR = obj({"id": TEXT, "title": TEXT, "url": TEXT, "edition": TEXT, "publication_date": PUBLICATION_DATE,
             "date_source": DOCUMENT, "statement_source": DOCUMENT, "proof_source": {"anyOf": [DOCUMENT, {"type": "null"}]},
             "relation": {"enum": ["same_result", "special_case", "extension", "different_method", "unclear"]},
             "statement_status": {"enum": ["matched", "partial", "unresolved"]}, "proof_status": {"enum": ["reviewed", "not_available", "unresolved"]}})
PROBLEM = obj({"id": TEXT, "title": TEXT, "url": TEXT, "version": TEXT, "source": MAYBE_SPAN,
               "parts": arr(obj({"id": TEXT, "claim": TEXT, "nodes": STRINGS}))})
PROBLEM_REVIEW = obj({"id": TEXT, "source": DOCUMENT, "version": TEXT,
                      "parts": arr(obj({"id": TEXT, "decision": {"enum": ["covered", "partial", "unresolved", "not_claimed"]}, "nodes": STRINGS, "reason": TEXT}))})
CONTRIBUTION_KIND = {"enum": ["result", "new_proof", "extension", "construction", "counterexample", "problem_solution"]}


def extend(schema, fields):
    """All v2 fields are required; an omitted census is never treated as empty."""
    return obj({**schema["properties"], **fields})


def install(schemas):
    """Called after the small shared schema primitives have been initialized."""
    for role in ("inventory", "independent_inventory"):
        inventory = schemas[role]
        props = inventory["properties"]
        node = props["nodes"]["items"]
        node["properties"]["required_checks"]["items"] = extend(node["properties"]["required_checks"]["items"],
                {"step": NULL_TEXT, "allowed_dependencies": STRINGS})
        inventory = extend(inventory, {"nodes": arr(extend(node, NODE_FIELDS)),
                         "citation_uses": arr(extend(props["citation_uses"]["items"], USE_FIELDS)),
                         "external_results": arr(EXTERNAL), "materials": arr(MATERIAL), "premises": arr(PREMISE), "references": arr(REFERENCE),
                         "sections": arr(obj({"id": TEXT, "ordinal": {"type": "integer", "minimum": 1}, "title": TEXT,
                                               "level": {"enum": ["document", "section", "subsection", "appendix"]}, "source": SPAN})),
                         "scope_resolution": arr(obj({"request": TEXT, "nodes": STRINGS, "reason": TEXT})), "problems": arr(PROBLEM),
                         "contributions": arr(extend(props["contributions"]["items"], {"kind": CONTRIBUTION_KIND, "problems": STRINGS}))})
        schemas[role] = inventory
    for role in ("statements", "proofs", "citations"):
        schemas[role] = extend(schemas[role], {"repairs": arr(REPAIR),
                                              "local_goals": arr(obj({"id": TEXT, "goal": TEXT})), "local_contexts": arr(CONTEXT)})
    for role in ("graph_review", "statement_review", "proof_review", "final_review"):
        schema = schemas[role]
        schemas[role] = extend(schema, {"findings": arr(extend(schema["properties"]["findings"]["items"], FINDING_FIELDS)),
                                        "proof_assessments": arr(ASSESSMENT), "repair_decisions": arr(REPAIR_REVIEW)})
    schemas["edition_review"] = obj({"pages": arr(obj({"file": TEXT, "page": {"type": "integer", "minimum": 1},
                                   "decision": {"enum": ["consistent", "different", "unresolved"]}, "reason": TEXT})),
                                    "reason": TEXT})
    schemas["final_review"] = extend(schemas["final_review"], {"interface_revision_decisions": arr(obj({"id": TEXT,
        "classification": {"enum": ["translation_repair", "source_update", "equivalent_reorganization", "review_correction", "unresolved"]}, "reason": TEXT}))})
    schemas["revision_review"] = obj({"plan_sha256": TEXT, "decisions": arr(REVISION_DECISION), "reason": TEXT})
    schemas["citations"]["properties"]["uses"]["items"] = extend(schemas["citations"]["properties"]["uses"]["items"],
        {"external": TEXT, "source_status": {"enum": ["verified", "incorrect", "unavailable", "unresolved"]},
         "source_locator": TEXT, "conditional_parameters": STRINGS})
    from .source_access import ACCESS
    # Optional for historical editions. An unavailable row without an access
    # record is still unresolved and can never qualify as a documented skip.
    schemas["citations"]["properties"]["uses"]["items"]["properties"]["edition_access"] = ACCESS
    literature = schemas["literature"]
    # Optional scoping preserves old records. An unscoped search belongs to every claim.
    literature["properties"]["searches"]["items"]["properties"]["claims"] = {
        "type":"array", "items":TEXT, "minItems":1, "uniqueItems":True}
    PRIOR["properties"]["impact"] = obj({
        "priority":{"enum":["material","unaffected","unresolved"]},
        "correctness":{"enum":["material","unaffected","unresolved"]},
        "limitation":TEXT, "reason":TEXT})
    claim = extend(literature["properties"]["claims"]["items"],
                   {"priors": arr(PRIOR), "adequacy": {"enum": ["supported", "overstated", "unresolved", "outside_scope"]}})
    claim["properties"]["kind_correction"] = obj({"registered_kind": CONTRIBUTION_KIND,
                                                  "reviewed_kind": CONTRIBUTION_KIND, "reason": TEXT})
    schemas["literature"] = extend(literature, {"claims": arr(claim), "problem_reviews": arr(PROBLEM_REVIEW)})
