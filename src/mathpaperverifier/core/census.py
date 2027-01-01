"""The independent source census records semantic observations, not a second project plan."""
from .contracts import require


def schema(node):
    from .schemas import SPAN, TEXT, NULL_TEXT, STRINGS, arr, obj

    observation = {"id": TEXT, "source": SPAN, "claim": TEXT}
    return obj({
        "census_kind": {"const": "source-first/1"},
        "sections": arr(obj({"id": TEXT, "source": SPAN, "reason": TEXT})),
        "nodes": arr(obj({
            **observation, "kind": node["properties"]["kind"], "section": TEXT,
            "dependencies": arr(obj({"target": TEXT, "role": {"enum": ["statement", "proof", "context"]},
                                     "source": SPAN, "reason": TEXT})),
            "clauses": arr(obj(observation)),
            "risks": arr(obj({**observation, "kind": node["properties"]["risks"]["items"]["properties"]["kind"]})),
            "proof_steps": arr(obj(observation)),
        })),
        "candidates": arr(obj({"id": TEXT, "node": NULL_TEXT, "reason": TEXT})),
        "excluded": arr(obj({"source": SPAN, "reason": TEXT})),
        "references": arr(obj({"source": SPAN, "role": {"enum": ["statement", "proof", "background"]},
                               "target": TEXT, "reason": TEXT})),
        "scope_resolution": arr(obj({"request": TEXT, "nodes": STRINGS, "reason": TEXT})),
    })


def validate(value, source, intake, config):
    from .policy import census_units, source_span, unique

    nodes, sections = unique(value["nodes"]), unique(value["sections"])
    require(nodes and sections, "The source-first census needs mathematical items and section coverage.")
    required = {entry["id"] for entry in intake["candidates"]}
    choices = unique(value["candidates"])
    require(choices.keys() == required, "The independent census must decide every presented formal candidate.")
    scopes = unique(value["scope_resolution"], "request")
    require(scopes.keys() == set(config["targets"]), "The independent census must resolve every requested target.")
    for scope in scopes.values():
        require(scope["nodes"] and set(scope["nodes"]) <= nodes.keys(), "A census target has no exact observed item.")
    for row in choices.values():
        require(row["node"] is None or row["node"] in nodes, "A formal candidate links to an unknown census item.")
    from collections import Counter
    invalid_edges = []
    for node in nodes.values():
        edges = Counter((edge["role"], edge["target"]) for edge in node["dependencies"])
        for (role, target), count in edges.items():
            reasons = []
            if target not in nodes:
                reasons.append("unknown target")
            if target == node["id"]:
                reasons.append("self-reference")
            if count > 1:
                reasons.append(f"repeated {count} times")
            if reasons:
                invalid_edges.append(f"{node['id']} --{role}--> {target} ({', '.join(reasons)})")
    require(not invalid_edges, "A census edge is unknown, duplicated or self-referential. " + " | ".join(invalid_edges))
    for node in nodes.values():
        require(node["section"] in sections, "A census item lacks a source section.")
        for key in ("clauses", "risks", "proof_steps"):
            unique(node[key])
        for row in [node, *node["clauses"], *node["risks"], *node["proof_steps"], *node["dependencies"]]:
            source_span(row["source"], source)
    for row in [*sections.values(), *value["excluded"], *value["references"]]:
        source_span(row["source"], source)
    census_units(value)
