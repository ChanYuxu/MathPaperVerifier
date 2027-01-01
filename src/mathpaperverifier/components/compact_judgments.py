"""Indexed replies. The agent still writes every judgment and every translation."""
from collections import Counter
from ..core.contracts import digest, load_json, require, write_json
from ..core.schemas import TEXT, arr, obj


def translation_table(packet, *, named=False):
    items = [[kind, name, value[field]] for kind, field in (("nodes", "statement"), ("local_goals", "goal"))
             for name, value in sorted(packet[kind].items())]
    if named:
        # Keep the Lean name beside its reading. A sequence number alone
        # can silently exchange adjacent, very similar formulas. A duplicate
        # use of one declaration still needs two separate readings.
        labels = [name.rsplit(".",1)[-1] for _,_,name in items]
        counts = Counter(labels)
        used, rows = set(), []
        for i,(label,item) in enumerate(zip(labels,items,strict=True),1):
            alias = label if label and counts[label]==1 else f"{i}:{label}"
            while alias in used:
                alias = f"{i}:{alias}"
            used.add(alias)
            rows.append([alias,*item])
        return {"sha256": digest([rows,packet]), "rows":rows, "named":True}
    return {"sha256": digest([items, packet]), "rows": [[i, *item] for i, item in enumerate(items, 1)]}


def translation_schema(base, table):
    key = ({"type":"string","enum":[row[0] for row in table["rows"]]}
           if table.get("named") and table["rows"] else {"type":"integer","minimum":1})
    entry = {"type": "array", "minItems": 2, "maxItems": 2, "items": False,
             "prefixItems": [key, TEXT]}
    return {"anyOf": [base, obj({"packet_sha256": {"const": table["sha256"]},
                                  "readings": {**arr(entry), "minItems": len(table["rows"]),
                                               "maxItems": len(table["rows"])}})]}


def expand_translations(value, table):
    if "packet_sha256" not in value:
        return value
    require(value["packet_sha256"] == table["sha256"], "Translation packet changed.")
    remaining = {index: (kind, key, name) for index, kind, key, name in table["rows"]}
    require(len(remaining)==len(table["rows"]),"Ambiguous declaration aliases in the translation packet.")
    kind_id = str if table.get("named") else int
    result = {"translations": [], "local_translations": []}
    for i, sentence in value["readings"]:
        require(type(i) is kind_id and i in remaining and sentence.strip(), "Unknown, repeated or empty translation.")
        kind, key, name = remaining.pop(i)
        if kind == "nodes":
            result["translations"].append({"node": key, "statement": name, "natural_language": sentence})
        else:
            result["local_translations"].append({"id": key, "goal": name, "natural_language": sentence})
    require(not remaining, "A declaration or local goal lacks its own translation.")
    return result


def preview_translations(work, filename):
    """Use only the blind packet. Duplicate prose is a prompt to inspect, never a verdict."""
    from ..core.files import inside
    from ..core.schemas import BACKTRANSLATION, validate

    table = load_json(inside(work, "translation-index.json"))
    packet = load_json(inside(work, "lean-only-packet.json"))
    packet["signature"] = load_json(inside(work, "lean-signature-full.json"))
    require(table == translation_table(packet, named=True), "Translation index and Lean packet disagree.")
    payload = load_json(inside(work, filename))
    aliases = {row[0] for row in table["rows"]}
    if isinstance(payload, dict) and isinstance(payload.get("readings"), list):
        counts = Counter(r[0] for r in payload["readings"] if isinstance(r, list) and r and isinstance(r[0], str))
        if aliases != counts.keys() or any(n > 1 for n in counts.values()):
            return {"ok": False, "publication": False, "missing": sorted(aliases - counts.keys()),
                    "unexpected": sorted(counts.keys() - aliases),
                    "repeated": sorted(k for k, n in counts.items() if n > 1)}
    validate(payload, translation_schema(BACKTRANSLATION, table))
    result = expand_translations(payload, table)
    readings = {}
    for category, entries, key, name in (("nodes", "translations", "node", "statement"),
                                          ("local_goals", "local_translations", "id", "goal")):
        rows = result[entries]
        require(len(rows) == len(packet[category]) and {r[key] for r in rows} == packet[category].keys(),
                "Give one reading per assigned declaration and local goal.")
        for row in rows:
            require(packet[category][row[key]][name] == row[name] and row["natural_language"].strip(),
                    "A reading is empty or names the wrong declaration.")
            text = " ".join(row["natural_language"].split())
            readings.setdefault(text, set()).add(row[name])
    return {"ok": True, "publication": False, "readings": len(aliases),
            "inspect_identical_readings": [sorted(names) for names in readings.values() if len(names) > 1]}


def response_guide(work, role, base, index, *, assignment_file=None, read_only=False):
    """Give the exact leaf types once, without repeatedly walking JSON schema variants."""
    types, seen = {}, {}

    def compact(rule):
        if "enum" in rule:
            return rule["enum"]
        if rule.get("type") == "object":
            key = digest(rule)
            if key in seen:
                return seen[key]
            name = "$" + str(len(seen) + 1)
            seen[key] = name
            required = rule.get("required", [])
            types[name] = {k if k in required else k + "?":
                           ([] if read_only and role=="graph_review" and k=="registry_edits" else compact(v))
                           for k, v in rule["properties"].items()}
            return name
        if rule.get("type") == "array":
            return [compact(rule["items"])] if isinstance(rule.get("items"), dict) else "tuple"
        if "anyOf" in rule:
            return {"choose": [compact(r) for r in rule["anyOf"]]}
        return rule.get("type", "see schema")

    top = compact(base)
    fields = dict(types[top])
    fields["checks"] = [["integer index", base["properties"]["checks"]["items"]["properties"]["decision"]["enum"],
                         "item-specific evidence and reason"]]
    fields["checklist_sha256"] = index["sha256"]
    types.pop(top)
    guide = {"role": role, "indexed_reply_fields": fields, "record_types": types,
             "assignment": ({"file": assignment_file, "lines": [2, 1 + len(index["rows"])]}
                            if assignment_file else [[r["id"], r["item"], r["aspect"]] for r in index["rows"]]),
             "notes": "Every row requires an explicit decision. '?' denotes an optional field. Full constraints in candidate-schema.json."}
    if role == "graph_review" and "matches" in fields:
        # Reflect the indexed wire format actually written by mpv_review.py.
        # The full and unpaired formats remain valid on disk.
        fields.pop("matches")
        fields["census_matches"] = [["integer index", "same decision enum", "reason",
                                     "owner ID or null", ["local check ID"], "match reason or null"]]
        guide["match_ids"] = [r["id"] for r in index["rows"]
                              if r["aspect"] == "coverage" and r["item"].startswith("census:")]
        guide["notes"] += (" Only match_ids take census_matches. All other individual IDs take checks. "
                           "A null match reason reuses your stated reason. Grouped decisions consume their IDs too.")
    write_json(work / "review-brief.json", guide)
    return "review-brief.json"
