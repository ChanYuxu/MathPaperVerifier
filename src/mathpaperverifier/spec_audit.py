"""Documentation coverage, intentionally separate from mathematical acceptance."""
import re

from .core.contracts import load_json, require
from .project import ROOT


def audit():
    value = load_json(ROOT / "docs/spec-audit.json")
    expected = set(re.findall(r"^\| ([1-7AB]\.\d+) [^|]+\|", (ROOT / value["normative_source"]).read_text(), re.M))
    actual = [row["id"] for row in value["requirements"]]
    require(len(actual) == len(set(actual)) and set(actual) == expected, "The specification audit has missing, duplicate or unknown requirement IDs.")
    for row in value["requirements"]:
        require(all(row.get(field) for field in ("evidence", "program", "agent", "reader", "implementation", "validation")), "Incomplete responsibility/evidence audit row: " + row["id"])
        require(all((ROOT / name).is_file() for name in row["implementation"]), "An implementation reference is missing: " + row["id"])
    return {"ok": True, "requirements": len(actual), "policy": value["policy"], "coverage": "all normative IDs and implementation file references",
            "real_paper_acceptance": False, "audit": str(ROOT / "docs/SPEC-AUDIT.md"),
            "dedicated_regression_pending": [row["id"] for row in value["requirements"] if not row["regressions"]]}
