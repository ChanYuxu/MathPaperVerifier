"""One explicit mathematical justification, with separately named and evidenced consequences.

A candidate family is frozen before any review. Membership only permits a form of
submission. The reviewer must choose every participating ID. No positive default.
"""
from collections import defaultdict

from ..core.contracts import require
from ..core.schemas import TEXT, STRINGS, arr, obj

ID = {"type": "integer", "minimum": 1}
IDS = {**arr(ID), "uniqueItems": True, "minItems": 2}
POSITIVE = {"enum": ["consistent", "valid"]}
# A paired reference is ONE printed occurrence with two independent registry keys.
# Preserve both explanations if the two roles were justified in different words.
PART = {"oneOf": [
    obj({"id": ID, "evidence": TEXT}),
    obj({"id": ID, "checks": STRINGS, "evidence": TEXT, "mapping": TEXT},
        ["id", "checks", "evidence"]),
    obj({"ids": {**arr(ID), "minItems": 1, "maxItems": 2, "uniqueItems": True},
         "target": TEXT, "role": TEXT, "evidence": TEXT, "second": TEXT},
        ["ids", "target", "role", "evidence"]),
]}
ANSWER = obj({"case": ID, "ids": IDS, "decision": POSITIVE, "reason": TEXT,
              "owner": TEXT, "parts": arr(PART), "group": ID},
             ["case", "ids", "decision", "reason", "owner", "parts"])


def plan(arguments, cards, keys, contexts, scope):
    """Do not join by text, proximity, historical voting pattern or task name."""
    if scope == "adjudication":
        return []
    ev = arguments.ev
    numbered = {key: i for i, key in keys.items()}
    twins = {}
    for independent, (site, target, role) in arguments.pairs.items():
        ids = [numbered.get((name, "dependency_role")) for name in (independent, site)]
        if all(ids):
            for i in ids:
                twins[i] = sorted(ids)
    # Any independent assignment at the same site must actually agree.
    # Missing counterparts on this task cannot be silently treated as singletons.
    paired_sites = set()
    if ev.view is not None:
        spans = defaultdict(list)
        for ref in ev.observed_references.values():
            f, lo, hi = ev.exact_passage(ref["source"])
            spans[f, ref["target"]].append((lo, hi))
        for name, row in ev.references.items():
            ref = row["candidate"]
            f, lo, hi = ev.exact_passage(ref["source"])
            if any(left < hi and lo < right for left, right in spans[f, ref["target"]]):
                paired_sites.add(name)
    cases = []
    for number, card in enumerate(cards, 1):
        category, owner = card["anchor"]
        if category != "registry" or owner not in ev.nodes:
            continue
        buckets = defaultdict(list)
        for i in card["ids"]:
            mode = (None, (), None)
            if i in contexts:
                group, old = contexts[i]
                prior = old.get("previous") or {}
                # Explicit individual assessment, no automatic selection of a
                # previous witness, even if two lists name the same checks.
                if (old.get("consequence") or old.get("owner_review") or old.get("alternative") or old.get("reopened_roles")
                        or old.get("context_pair") or old.get("guards") not in ([], ["reconciliation"])
                        or prior.get("decision") not in POSITIVE["enum"]
                        or (prior.get("item"), prior.get("aspect")) != keys[i]):
                    continue
                mode = (group, tuple(old["guards"]), prior["decision"])
            buckets[mode].append(i)
        for (group, _, verdict), members in buckets.items():
            current = set(members)
            registry, observations, references = [], defaultdict(list), []
            for i in sorted(members):
                item, aspect = keys[i]
                if aspect in ("inventory", "dependencies") and item == owner:
                    registry.append(i)
                elif aspect == "coverage" and item.startswith("census:"):
                    obs = ev.observations[item[7:]]
                    if obs["kind"] not in ("node", "step", "clause"):
                        continue
                    if group and (contexts[i][1].get("previous_match") or {}).get("node") != owner:
                        continue
                    observations[obs["node"]].append(i)
                elif aspect == "dependency_role":
                    if ev.view is None or (i not in twins and item in paired_sites):
                        continue
                    ids = twins.get(i, [i])
                    if i != ids[0] or not set(ids) <= current:
                        continue
                    site = next((ev.references[keys[j][0]] for j in ids if keys[j][0] in ev.references), None)
                    if not site or site["node"] != owner:
                        continue
                    ref, resolution = site["candidate"], site["resolution"]
                    if (resolution.get("node") != owner or not resolution.get("role")
                            or not resolution.get("source") or ref.get("target") != resolution.get("target")
                            or ref.get("command") != resolution.get("command")
                            or ev.exact_passage(ref["source"]) != ev.exact_passage(resolution["source"])):
                        continue
                    references.append([ids, ref["target"], resolution["role"]])
            # Only the explicitly reviewed dependency account may collect
            # the supporting reference occurrences. Never link two trees.
            deps = next((i for i in registry if keys[i][1] == "dependencies"), None)
            if not deps:
                references = []
            links = next(iter(observations.values())) if len(observations) == 1 else []
            if len(registry) + len(links) + len(references) < 2:
                continue
            cases.append(dict(case=len(cases)+1, card=number, owner=owner, group=group,
                              decision=verdict, registry=registry, dependencies=deps, links=links,
                              references=references))
    return cases


def members(case):
    return set(case["registry"] + case["links"] + [i for ids, _, _ in case["references"] for i in ids])


def lower(answer, cases, keys, context, value):
    """Full explicit re-reading. A changed match or objection stays on the ordinary path."""
    case = cases.get(answer["case"])
    require(case and answer["owner"] == case["owner"] and answer["reason"].strip()
            and answer.get("group") == case["group"]
            and (not case["group"] or case["decision"] == answer["decision"]),
            "Wrong mathematical owner, context or changed decision.")
    displayed = [i for part in answer["parts"] for i in (part["ids"] if "ids" in part else [part["id"]])]
    require(displayed == answer["ids"] and len(set(displayed)) == len(displayed)
            and set(displayed) <= members(case) and len(answer["parts"]) >= 2,
            "Give each selected check exactly once with its own local grounds.")
    decision, owner = answer["decision"], answer["owner"]
    for part in answer["parts"]:
        text = part["evidence"]
        require(text.strip(), "An argument requires specific evidence for each consequence.")
        if "ids" in part:
            ids = part["ids"]
            require(case["dependencies"] in displayed and
                    [ids, part["target"], part["role"]] in case["references"]
                    and ("second" not in part or len(ids)==2 and part["second"].strip()),
                    "Reference requires the exact occurrence, both assigned IDs, role, target and dependency judgment.")
            for pos, i in enumerate(ids):
                require(keys[i]["aspect"]=="dependency_role", "Foreign reference.")
                value["checks"].append([i, decision, part.get("second",text) if pos else text])
            continue
        i = part["id"]
        if i in case["registry"]:
            require(keys[i]["item"] == owner and keys[i]["aspect"] in {"inventory","dependencies"}
                    and "checks" not in part, "Expected a judgment on this registry entry.")
            value["checks"].append([i, decision, text])
        else:
            ids = part.get("checks")
            require(i in case["links"] and keys[i]["aspect"]=="coverage" and keys[i]["item"].startswith("census:")
                    and ids is not None and len(set(ids))==len(ids) and part.get("mapping",text).strip(),
                    "Select each observation's exact checks and give a local reason.")
            if case["group"]:
                previous = context[i]["previous_match"]
                require(previous["observed"] == keys[i]["item"][7:] and previous["node"]==owner
                        and ids==previous["checks"], "Changed witness needs its own assessment.")
            value["census_matches"].append([i,decision,text,owner,ids,part.get("mapping")])
