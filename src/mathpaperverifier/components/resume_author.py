"""Optional helper in the native writer's own work directory."""
import json
from pathlib import Path


def pick(*numbers):
    """Return a draft with just the explicitly selected item numbers. No writes."""
    root = Path(__file__).resolve().parent
    available = json.loads((root / "reopened-bindings.json").read_text(encoding="utf-8"))
    result = json.loads((root / "lean-index-template.json").read_text(encoding="utf-8"))
    return _extend(result,available,numbers)


def working(*numbers):
    """Prepare the provisional author's explicit re-selection on this exact index."""
    root = Path(__file__).resolve().parent
    available = json.loads((root / "reopened-bindings.json").read_text(encoding="utf-8"))
    packet = json.loads((root / "continued-index.json").read_text(encoding="utf-8"))
    _extend(packet["candidate"], available, numbers, provisional=True)
    return packet


def _statement(choice):
    if isinstance(choice,str):
        return choice, None
    return choice.get("statement",choice.get("proved")),choice.get("construction")


def _extend(result,available,numbers,*,provisional=False):
    rows = {r["id"]: r for r in available["rows"]}
    if not numbers or len(set(numbers)) != len(numbers) or not all(type(n) is int and n in rows for n in numbers):
        raise ValueError("Select distinct, reviewed item numbers from reopened-bindings.json.")
    for n in numbers:
        choices = rows[n]["proposed"]
        for key in ("nodes", "goals"):
            for item in choices[key].keys() & result[key].keys():
                old = result[key][item]
                if (not provisional or key != "nodes" or _statement(old) != _statement(choices[key][item])
                        or (not isinstance(old,str) and (old.get("proof") or old.get("proved")))):
                    raise ValueError("Overlapping choices.")
            result[key].update(choices[key])
        for key in ("premises", "steps"):
            result[key].extend(choices[key])
    return result
