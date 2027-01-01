"""Step 2 reading units. Routing never decides source ownership or eligibility."""
from collections import Counter, defaultdict
from copy import deepcopy

from ..core.contracts import ContractError, digest, digest_without, index_by_id, load_json, manifest_hashes, require
from ..core.schemas import TEXT, STRINGS, arr, obj, validate
from .review_state import Snapshot as ReviewEvidence
from . import argument_judgment
from .graph_locality import balanced_scopes, review_load

PACKET = "argument-review.json"
RECEIPT = "checks/argument-decisions.json"
FORMAT = "mpv-argument-review/2"
NUMBER = {"type": "integer", "minimum": 1}
POSITIVE = {"enum": ["consistent", "valid"]}
COMMON = {"unit": NUMBER, "ids": {**arr(NUMBER), "uniqueItems": True, "minItems": 2},
          "decision": POSITIVE, "reason": TEXT}
PART = {"oneOf": [obj({"id": NUMBER,"evidence": TEXT}),
                  obj({"id": NUMBER,"evidence": TEXT,"checks": STRINGS,"mapping": TEXT},
                      ["id","evidence","checks"])]}
ANSWER = {"oneOf": [
    argument_judgment.ANSWER,
    obj({"problem": NUMBER,"ids": COMMON["ids"],"owner": TEXT,"decision": POSITIVE,
         "reason": TEXT,"parts": arr(PART)}),
    obj({**COMMON, "target": TEXT, "role": TEXT}),
    obj({**COMMON, "owner": TEXT, "links": arr(obj({"id": NUMBER, "checks": STRINGS, "evidence": TEXT}))}),
    obj({**COMMON, "group": NUMBER}),
]}


class Arguments:
    """One independent observation tree, registered argument or global question per reading.

    A *unique* overlapping statement is a navigation hint only. Shared passages,
    ambiguous owners and roles are never grounds for inferring a correspondence.
    """
    def __init__(self, inputs):
        self.inputs = inputs
        ev = self.ev = ReviewEvidence(inputs)
        self.manifests = manifest_hashes(inputs)
        self.routing, self.pairs = {}, {}
        if ev.view is None:
            return
        by_file = defaultdict(list)
        for nid, node in ev.nodes.items():
            f, a, b = ev.exact_passage(node["source"])
            by_file[f].append((a, b, nid))
        for oid, obs in ev.observation_nodes.items():
            f, a, b = ev.exact_passage(obs["source"])
            overlapping = [nid for start, end, nid in by_file[f] if a < end and start < b]
            if len(overlapping) == 1:
                self.routing[oid] = overlapping[0]
        counts = Counter(r["candidate"]["id"] for refs in ev.reference_occurrences.values() for r in refs)
        for iid, refs in ev.reference_occurrences.items():
            if len(refs) != 1:
                continue
            row = refs[0]
            src, binding, obs = row["candidate"], row["resolution"], ev.observed_references[iid]
            if (counts[src["id"]] == 1 and src["target"] == obs["target"] == binding.get("target")
                    and obs["role"] == binding["role"] and binding.get("node") == row["node"] and binding.get("source")
                    and binding.get("command") == src.get("command")
                    and ev.exact_passage(src["source"]) == ev.exact_passage(obs["source"])
                    == ev.exact_passage(binding["source"])):
                self.pairs[iid] = (row["node"] + "/" + src["id"], src["target"], obs["role"])

    def anchor(self, key):
        item, aspect = key
        if aspect in ("inventory", "dependencies"):
            return "registry", item
        if aspect == "dependency_role":
            refs = self.ev.reference_occurrences.get(item, [])
            if item in self.ev.references:
                return "registry", self.ev.references[item]["node"]
            if len(refs) == 1:
                return "registry", refs[0]["node"]
        if item.startswith("census:") and aspect == "coverage":
            oid = self.ev.observations[item[7:]]["node"]
            return ("registry", self.routing[oid]) if oid in self.routing else ("observation", oid)
        return aspect, item

    def distribute(self, assigned, positions, read_only):
        """Rebalance intact arguments only among equally independent readers."""
        pool = {n: v for n, v in assigned.items() if n.startswith("source-") and read_only(v)}
        if len(pool) < 2:
            return assigned
        clusters = defaultdict(set)
        for key in set().union(*pool.values()):
            clusters[self.anchor(key)].add(key)
        if len(clusters) < len(pool):
            return assigned
        ordered = {(min(positions.get(k, ("", 0)) for k in rows), anchor): rows
                   for anchor, rows in clusters.items()}
        groups = balanced_scopes(ordered, self.ev.inventory, len(pool))
        before = max(review_load(v, self.ev.inventory) for v in pool.values())
        after = max(review_load(v, self.ev.inventory) for v in groups)
        # Do not serialize many readers behind a single huge argument.
        if after > before * 1.10 or not all(map(read_only, groups)):
            return assigned
        from .reading_partition import improve
        groups = improve(self.inputs, self.ev, clusters, groups, before*1.10, read_only)
        require(set().union(*groups) == set().union(*pool.values())
                and sum(map(len, groups)) == sum(map(len, pool.values())), "Lost a source question.")
        return {**assigned, **dict(zip(pool, groups, strict=True))}

    def packet(self, index, delta, reading, *, scope, attempt, prior, impact):
        ids = {(r["item"], r["aspect"]): r["id"] for r in index["rows"]}
        cards, families = defaultdict(list), defaultdict(list)
        order = {i: n for n, p in enumerate(reading["positions"]) for i, _ in p["rows"]}
        contexts = {r["id"]: (g["group"], r) for g in (delta or {}).get("groups", []) for r in g["items"]}
        # Local objections must be answered individually on the delta path.
        # The existing fully witnessed, fresh answer remains available, with
        # no old checks imported. Never bundle alternative witness selections.
        fresh = {i for i,(_,choice) in contexts.items()
                 if choice.get("owner_review") and not choice.get("alternative") and not choice.get("reopened_roles")}
        for key, i in ids.items():
            cards[self.anchor(key)].append(i)
        units = []
        def add(kind, members, **extra):
            if len(members) >= 2:
                units.append({"unit": len(units)+1, "kind": kind, "ids": sorted(members), **extra})

        for iid, (ref, target, role) in sorted(self.pairs.items()):
            pair = [ids.get((item, "dependency_role")) for item in (iid, ref)]
            if all(pair) and not (contexts.keys() & set(pair)) - fresh:
                add("occurrence", pair, target=target, role=role)
        for key, i in ids.items():
            item, aspect = key
            obs = self.ev.observations.get(item[7:]) if item.startswith("census:") else None
            if i in contexts and i not in fresh:
                group, choice = contexts[i]
                if choice.get("alternative") or choice.get("owner_review") or choice.get("reopened_roles") or choice.get("consequence"):
                    continue  # Two distinct selections require an individual comparison.
                # Common effect only within the same consumer and exact change,
                # with individual earlier reasons, matching claims and guards.
                if (scope != "adjudication" and aspect in {"inventory","dependencies"}
                        and choice["guards"] in ([],["reconciliation"])):
                    subject = ("registered", item)
                elif aspect == "dependency_role":
                    twin = self.pairs.get(item)
                    ref = twin[0] if twin else item
                    if ref not in self.ev.references:
                        continue
                    subject = ("reference", ref)
                elif (obs and obs["kind"] in {"step", "clause","node"} and choice["previous_match"]
                      and (obs["kind"]!="node" or scope!="adjudication")):
                    owner = choice["previous_match"]["node"]
                    if (scope!="adjudication" and choice["guards"] in ([],["reconciliation"])
                            and self.anchor(key)==("registry",owner)):
                        subject = ("observation",obs["node"],owner)
                    else:
                        subject = (obs["kind"], obs["node"], owner)
                    if subject[-1] is None:
                        continue
                else:
                    continue
                families["effect", group, subject, tuple(choice["guards"]), choice["previous"]["decision"]].append(i)
            elif obs and obs["kind"] in {"step", "clause"}:
                # No owner or certificate is selected by the controller.
                families["correspondence", None, (obs["kind"], obs["node"])].append(i)
        # A registry owner and its unique, independently matched observation
        # tree may share ONE impact question. Different changes, guards,
        # decisions, owners, risk and reference roles never follow by analogy.
        attached = defaultdict(list)
        for family in families:
            kind,group,subject,*rest = family
            if kind=="effect" and subject[0]=="observation":
                attached[kind,group,("registered",subject[-1]),*rest].append(family)
        for parent,trees in attached.items():
            if len(trees)==1 and parent in families:
                families[parent].extend(families.pop(trees[0]))
        for family, members in families.items():
            kind, group, subject = family[:3]
            add(kind, members, subject=list(subject), **({"group": group} if group else {}))
        mapping = {i: u["unit"] for u in units for i in u["ids"]}
        require(sum(len(u["ids"]) for u in units) == len(mapping), "Overlapping joint decisions.")
        readings = []
        for anchor, members in sorted(cards.items(), key=lambda row: (min(order[i] for i in row[1]), row[0])):
            numbers = sorted({mapping[i] for i in members if i in mapping})
            require(all(set(units[n-1]["ids"]) <= set(members) for n in numbers), "Question crosses arguments.")
            readings.append({"anchor": list(anchor), "ids": sorted(members, key=lambda i: (order[i], i)),
                             "units": numbers})
        # A problem is an alternative to individual rows or the smaller units.
        # Only combine one independent observation tree with one suggested
        # registry owner. Overlapping, unrelated observations stay separate.
        by_id = {i:key for key,i in ids.items()}
        problems = []
        for number,card in enumerate(readings,1):
            if scope=="adjudication":
                break  # Contested primary decisions keep their dedicated protocol.
            roots, primary = defaultdict(list), []
            for i in card["ids"]:
                item, aspect = by_id[i]
                if i in contexts and i not in fresh:
                    continue
                if aspect in {"inventory","dependencies"}:
                    primary.append(i)
                elif item.startswith("census:") and aspect == "coverage":
                    observed = self.ev.observations[item[7:]]
                    if observed["kind"] in ("node","step","clause"):
                        roots[observed["node"]].append(i)
            if len(roots) == 1:
                next(iter(roots.values())).extend(primary)
            elif primary:
                roots[None] = primary
            for root, members in roots.items():
                if len(members)<2:
                    continue
                problems.append(dict(problem=len(problems)+1, card=number, observation=root,
                                     ids=sorted(members), registry=sorted(set(primary).intersection(members))))
        cases = argument_judgment.plan(self, readings, by_id, contexts, scope)
        body = {"schema": FORMAT, "cases": cases, "attempt": attempt, "scope": scope, "inputs": self.manifests,
                "problems":problems,
                "checklist_sha256": index["sha256"], "context_sha256": delta and delta["sha256"],
                "reading_sha256": digest(reading), "prior_sha256": digest(prior),
                "impact_sha256": impact and impact["sha256"], "cards": readings, "units": units}
        return {**body, "sha256": digest(body)}


def verify(packet, signature, index, delta):
    require(packet["schema"] == FORMAT and signature == packet["sha256"] ==
            digest_without(packet, "sha256")
            and packet["checklist_sha256"] == index["sha256"] == digest(index["rows"])
            and packet["context_sha256"] == (delta and delta["sha256"])
            and (not delta or delta["sha256"] == digest_without(delta, "sha256"))
            and Counter(i for c in packet["cards"] for i in c["ids"]) == Counter(r["id"] for r in index["rows"]),
            "Changed argument evidence or assigned checklist.")


def extend_schema(contract):
    # The original lossless, individual form is always available.
    variants = [obj({**v["properties"], "argument_sha256": TEXT, "argument_reviews": {**arr(ANSWER), "minItems": 1}},
                    [*v["required"], "argument_sha256", "argument_reviews"])
                for v in contract["anyOf"] if "census_matches" in v["properties"]]
    return {"anyOf": [*contract["anyOf"], *variants]}


def expand(payload, packet, index, delta):
    """Lower explicit evidence decisions into the ordinary indexed contract."""
    if "argument_reviews" not in payload:
        return payload, []
    value = deepcopy(payload)
    verify(packet, value.pop("argument_sha256"), index, delta)
    require(value.get("checklist_sha256") == index["sha256"], "Foreign checklist.")
    units = {u["unit"]: u for u in packet["units"]}
    problems = {p["problem"]:p for p in packet.get("problems",[])}
    keys = index_by_id(index["rows"])
    cases = {c["case"]:c for c in packet.get("cases", [])}
    context = {r["id"]: r for g in (delta or {}).get("groups", []) for r in g["items"]}
    answers = value.pop("argument_reviews")
    for answer in answers:
        validate(answer, ANSWER)
        if "case" in answer:
            argument_judgment.lower(answer, cases, keys, context, value)
            continue
        if "problem" in answer:
            problem = problems.pop(answer["problem"],None)
            require(problem and answer["ids"] == problem["ids"] == [p["id"] for p in answer["parts"]]
                    and answer["reason"].strip() and answer["owner"].strip(),
                    "Decide every problem member by ID with one owner and a common justification.")
            owner = answer["owner"]
            for part in answer["parts"]:
                i = part["id"]
                reason = part["evidence"]
                require(reason.strip(), "Each problem member needs a stand-alone local explanation.")
                if i in problem["registry"]:
                    require(keys[i]["aspect"] in {"inventory","dependencies"} and keys[i]["item"] == owner
                            and "checks" not in part, "Registry question needs evidence for this exact owner.")
                    value["checks"].append([i,answer["decision"],reason])
                else:
                    require(keys[i]["aspect"]=="coverage" and keys[i]["item"].startswith("census:")
                            and "checks" in part and len(part["checks"])==len(set(part["checks"]))
                            and part.get("mapping",reason).strip(), "Missing or repeated local witness.")
                    value["census_matches"].append([i,answer["decision"],reason,owner,part["checks"],part.get("mapping")])
            continue
        unit = units.pop(answer["unit"], None)
        reason, decision = answer["reason"].strip(), answer["decision"]
        require(unit and reason and unit["ids"] == answer["ids"], "Give the exact unit, ordered IDs and evidence.")
        if unit["kind"] == "occurrence":
            require((answer.get("target"), answer.get("role")) == (unit["target"], unit["role"]),
                    "Wrong cited target or role. Split the two decisions.")
            value["checks"].extend([i, decision, reason] for i in unit["ids"])
        elif unit["kind"] == "effect":
            require(answer.get("group") == unit["group"] and delta and
                    value.setdefault("context_sha256", delta["sha256"]) == delta["sha256"],
                    "Wrong change group or stale argument.")
            value.setdefault("context_reviews", []).append({"group": unit["group"], "reason": reason,
                "rows": [{"id": i, "decision": decision} for i in unit["ids"]]})
        else:
            links = answer.get("links", [])
            require(unit["kind"] == "correspondence" and [r["id"] for r in links] == unit["ids"]
                    and answer["owner"].strip(),
                    "Each named observation needs its own evidence.")
            for link in links:
                require(link["evidence"].strip() and len(set(link["checks"])) == len(link["checks"]),
                        "Give the precise witness and distinct local checks for each observation.")
                evidence = reason + " " + link["evidence"].strip()
                value["census_matches"].append([link["id"], decision, evidence, answer["owner"], link["checks"], None])
    covered = [r[0] for field in ("checks", "census_matches") for r in value[field]]
    covered += [r["id"] for g in value.get("context_reviews", []) for r in g["rows"]]
    require(Counter(covered) == Counter(keys.keys()), "Missing, repeated or foreign argument decision.")
    return value, answers


def check_files(work, packet):
    from ..core.files import inside
    try:
        require(load_json(inside(work, PACKET)) == packet and
                digest(load_json(inside(work, "source-round.json"))) == packet["reading_sha256"],
                "The assigned argument or source reading was altered.")
        if packet["prior_sha256"] != digest([]):
            require(digest(load_json(inside(work, "prior-graph-findings.json"))) == packet["prior_sha256"],
                    "Changed prior findings.")
        if packet["impact_sha256"]:
            impact = load_json(inside(work, "coverage-impact.json"))
            require(impact["sha256"] == packet["impact_sha256"] == digest_without(impact, "sha256"),
                    "Changed scope impact.")
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ContractError("Missing or changed argument evidence: " + str(error)) from error


def receipt(packet, answers, index, session):
    keys = index_by_id(index["rows"])
    rows = [{"answer": answer, "members": [keys[i] for i in answer["ids"]]} for answer in answers]
    count = sum(len(row["members"]) for row in rows)
    return {"session": session, "argument_sha256": packet["sha256"], "joint": rows,
            "counts": {"questions": len(rows), "checks": count, "individual": len(keys)-count}}
