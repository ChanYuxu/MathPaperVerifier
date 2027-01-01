"""One inventory projection for first reading, publication and independent navigation.

The inventory remains authoritative. No observations, verdicts, or past objections
enter the projection. Question links are not local certificates.
"""
from collections import defaultdict
from hashlib import sha256

from ..core.contracts import digest, load_json, require, write_json
from ..core.files import inside, file_sha256
from ..core.policy import data, payload_path
from .argument_questions import PROMPTS, scan
from .object_flow import compile_uses

FILE = "source-arguments.json"
SCHEMA = "mpv-source-arguments/1"


class Sources:
    """Load each source once. Store exact character offsets, never a fuzzy match."""
    def __init__(self, view):
        self.view = view
        self.files, self.rows, self.positions = {}, {}, {}
        self.spans, self.ids = [], {}
        self.reads = 0

    def lines(self, name):
        if name not in self.files:
            raw = inside(self.view, name).read_bytes()
            self.files[name] = sha256(raw).hexdigest()
            text = raw.decode("utf-8").replace("\r\n","\n").replace("\r","\n")
            self.rows[name] = text.splitlines()
            starts = [0]
            for line in text.splitlines(keepends=True):
                starts.append(starts[-1]+len(line))
            self.positions[name] = starts
        return self.rows[name]

    def key(self, span):
        if span is None:
            return None
        name, a, b = span["file"], span["start_line"], span["end_line"]
        lines = self.lines(name)
        require(1 <= a <= b <= len(lines), "Argument passage outside frozen source.")
        block = "\n".join(lines[a-1:b])
        text = span["excerpt"]
        offsets = span.get("offsets")
        if offsets:
            start, end = offsets["start"], offsets["end"]
        else:
            start = block.find(text)
            require(block.find(text,start+1)<0,"Ambiguous argument passage.")
            end = start+len(text)
        require(0 <= start < end <= len(block) and block[start:end]==text, "Inexact argument evidence.")
        base = self.positions[name][a-1]
        self.reads += 1
        # Retain even two different source envelopes of the same substring.
        key = (name,a,b,base+start,base+end)
        if key not in self.ids:
            self.spans.append(dict(file=name, lines=[a,b], offsets=[base+start,base+end],
                                   sha256=sha256(text.encode()).hexdigest()))
            self.ids[key] = len(self.spans)
        return self.ids[key]


def build(inventory, view, *, regional=False):
    src = Sources(view)
    nodes = {n["id"]:n for n in inventory["nodes"]}
    facts = {}
    for p in inventory["premises"]:
        facts[p["id"]] = dict(node=p["node"], kind=p["kind"], step=p["step"], source=src.key(p["source"]),
                              claim=p["claim"], dependencies=p["dependencies"],
                              support=[dict(at=src.key(v["source"]), role=v["role"], reason=v["reason"],
                                            producer=v.get("producer"))
                                       for v in p.get("supporting_sources",[])], consumers=[])
    require(len(nodes)==len(inventory["nodes"]) and len(facts)==len(inventory["premises"]),
            "Ambiguous argument identities.")
    arg = {}
    routes = []
    for key,n in nodes.items():
        by_step = defaultdict(list)
        checks = {}
        for c in n["required_checks"]:
            checks[c["id"]] = dict(kind=c["kind"], at=src.key(c["source"]), claim=c["claim"],
                                   step=c["step"], allowed=c["allowed_dependencies"])
            if c["step"] is not None:
                by_step[c["step"]].append(c["id"])
        edges = {r:n[r+"_dependencies"] for r in ("statement","proof","context")}
        steps = []
        for s in n["proof_steps"]:
            at = src.key(s["source"])
            steps.append(dict(id=s["id"],at=at,claim=s["claim"],inputs=s["premises"],goals=by_step[s["id"]]))
            for pid in s["premises"]:
                require(regional or pid in facts,"Unbound premise in argument projection.")
                if pid not in facts:
                    continue
                p = facts[pid]
                p["consumers"].append([key,s["id"],at])
                for dep in p["dependencies"]:
                    roles = [r for r in edges if dep in edges[r]]
                    require(regional or dep==key or {"statement","proof"}.intersection(roles),
                            "A consumed source is missing from the registered dependencies.")
                    routes.append(dict(node=key, step=s["id"], premise=pid, target=dep, roles=roles))
        arg[key] = dict(statement=src.key(n["source"]), proof=src.key(n.get("proof_source")),
                        sources=[[v["role"],src.key(v["span"])] for v in n["sources"]],
                        edges=edges, checks=checks, steps=steps, references=[], citations=[],
                        clauses=[dict(id=c["id"],at=src.key(c["source"]),claim=c["claim"],goal=c["check"],
                                      type_inputs=c.get("type_inputs"),**({"roles":c["roles"]} if "roles" in c else {}))
                                 for c in n["clauses"]],
                        risks=[dict(id=r["id"],kind=r["kind"],at=src.key(r["source"]),claim=r["claim"],goals=r["checks"])
                               for r in n["risks"]])
    for field, dest in (("references","references"),("citation_uses","citations")):
        for r in inventory[field]:
            if regional and r["node"] not in arg:
                continue
            arg[r["node"]][dest].append({**r,"source":src.key(r["source"])})
    prompts = dict(scan(inventory,src.lines))
    for nid,record in arg.items():
        record["focus"] = prompts.get(nid,[])
    return dict(schema=SCHEMA, regional=regional, inventory_sha256=digest(inventory),
                object_uses=compile_uses(inventory,src.lines),
                files=src.files, spans=src.spans, locations=src.reads, premises=facts, arguments=arg,
                routes=routes, prompts={k:PROMPTS[k] for k in sorted({q["rule"] for v in prompts.values() for q in v})},
                advisory_only=True)


def publish(work, inventory, view, *, regional=False):
    plan = build(inventory,view,regional=regional)
    write_json(work/FILE,plan)
    questions=[q for row in plan["object_uses"]["owners"].values() for q in row["questions"]]
    sites=[s for n in inventory["nodes"] for s in n["proof_steps"] if s["premises"]]
    checked = sum(any(c["step"] == s["id"] for c in n["required_checks"])
                  for n in inventory["nodes"] for s in n["proof_steps"] if s["premises"])
    return dict(file=FILE, sha256=file_sha256(work/FILE), inventory_sha256=plan["inventory_sha256"],
                use_coverage={"steps_with_inputs":len(sites),"checked_steps":checked,"mapped_steps":sum("input_uses" in s for s in sites),
                              "mapped_uses":sum(len(s.get("input_uses",())) for s in sites)},
                role_coverage={"clauses":sum(len(n["clauses"]) for n in inventory["nodes"]),
                               "mapped":sum("roles" in c for n in inventory["nodes"] for c in n["clauses"])},
                context_signals=sum(len(row.get("context",())) for row in plan["object_uses"]["owners"].values()),
                locations=plan["locations"], unique=len(plan["spans"]), routes=len(plan["routes"]),
                focus={name:len(v["focus"]) for name,v in plan["arguments"].items() if v["focus"]},
                object_questions={key:sum(q['level']==key for q in questions) for key in ('check','inspect')},
                regional=regional, advisory_only=True)


def reader_focus(inputs, owners, view):
    """Route optional questions only to the registry IDs actually assigned.

    Old snapshots have no index. Reconstruct from that prefix's canonical
    inventory alone. Never fall back from a damaged or different binding.
    """
    if not owners:
        return {}
    inv = data(inputs,"inventory")
    meta = data(inputs,"inventory_checks").get("argument_index")
    if meta is None:
        # Replay and old packages: no need to replicate the full evidence map.
        sources = Sources(view)
        prompts = dict(scan(inv,sources.lines))
    else:
        path = payload_path(inputs,"inventory_checks",FILE)
        require(meta["file"]==FILE and file_sha256(path)==meta["sha256"],
                "Source argument index changed.")
        index = load_json(path)
        require(index["schema"]==SCHEMA and not index["regional"] and index["advisory_only"]
                and digest(inv)==meta["inventory_sha256"]==index["inventory_sha256"],
                "Argument index is from another inventory.")
        require(set(index["arguments"])=={n["id"] for n in inv["nodes"]} and all(
                sha256(inside(view,name).read_bytes()).hexdigest()==signature
                for name,signature in index["files"].items()), "Source arguments no longer match this edition.")
        prompts = {k:r["focus"] for k,r in index["arguments"].items()}
    return {owner:prompts[owner] for owner in sorted(owners) if prompts.get(owner)}
