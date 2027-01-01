"""Check fields that the compiler gate resolves as declaration names."""
import re


DECLARATION_NAME = re.compile(r"[\w'.]+")


def certificate_type_errors(checks, actual, *, sparse=False):
    tables = {negated: {(row["interface"], row["proof"]): row["equal"] for row in actual.get(field, [])}
              for negated, field in ((False, "statement_comparisons"), (True, "statement_negations"))}
    errors = []
    for row in checks:
        name_pair = (row["goal"], row["proof"])
        table = tables[row["outcome"] == "refuted"]
        expected = row["outcome"] != "distinct"
        if sparse and name_pair not in table:
            continue
        actual_equality = table.get(name_pair)
        if actual_equality is not expected:
            errors.append({"certificate": row.get("id") or row.get("goal"), "goal": row["goal"], "proof": row["proof"],
                           "expected": row["outcome"], "definitionally_equal": actual_equality})
    return errors


def invalid_declaration_names(candidate):
    errors = []

    def names(group, row, fields, *, index):
        for field in fields:
            current = row.get(field)
            for name in current if isinstance(current, list) else [current]:
                if name and not DECLARATION_NAME.fullmatch(name):
                    errors.append({"field": group + "." + field, "item": index, "value": name})

    for row in candidate["mappings"]:
        names("mapping", row, ("statement", "proof", "construction", "conditional_goal", "conditional_proof",
                               "conditional_parameters"), index=row["node"])
    for row in candidate["local_goals"]:
        names("local_goal", row, ("goal",), index=row["id"])
    for row in candidate["local_checks"]:
        names("local_check", row, ("goal", "proof"), index=row["id"])
    for row in candidate["local_contexts"]:
        for premise in row["premises"]:
            if premise["certificate"]:
                names("local_context.certificate", premise["certificate"], ("goal", "proof"), index=row["id"] + "/" + premise["id"])
    for row in candidate["proof_steps"]:
        names("proof_step", row, ("declarations",), index=row["node"] + "/" + row["step"])
    for row in candidate["repairs"]:
        names("repair", row, ("original_goal", "revised_goal", "revised_proof", "original_certificate", "added_lemmas"), index=row["id"])
    for row in candidate.get("uses", ()):
        names("citation", row, ("result_declaration", "conditional_parameters"), index=row["id"])
        for certificate in row["premises"] + ([row["conclusion"]] if row["conclusion"] else []):
            names("citation.certificate", certificate, ("goal", "proof"), index=row["id"] + "/" + certificate["id"])
    return errors
